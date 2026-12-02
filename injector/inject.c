// Root ptrace .so injector for 32-bit ARM Android.
//
// Attaches to a running process (by name or PID) and forces it to
// dlopen() our overlay library, without repackaging or re-signing the APK.
// Must run as root (su), because ptrace of another app's process needs it.
//
// Technique (classic remote-call injection):
//   * A shared library mapped into two processes sits at different base
//     addresses but has the same internal layout, so a function's address in
//     the target = local_address - local_base + target_base. We resolve
//     dlopen/dlsym/dlerror (libdl) and mmap (libc) this way.
//   * We save the target's registers, allocate a scratch buffer in the target
//     with a remote mmap() call, write the .so path into it, then make a remote
//     dlopen(path, RTLD_NOW) call and read the returned handle. Registers are
//     restored and the process is detached, so it keeps running.
//
// Namespace note (Android 7+): the dynamic linker picks the library namespace
// from dlopen's return address. We set the remote LR into libg.so's mapping so
// dlopen runs in the *app's* namespace and is allowed to load our library from
// the app's own paths. The same libg address doubles as the return trap we
// catch (it is not executed: we stop the moment control returns there).
//
// Build: injector/build.sh   (NDK, armeabi-v7a)
// Usage: inject <process-name|-p pid> <abs-path-to-libmodmenu.so> [libg.so]

#include <dlfcn.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/ptrace.h>
#include <sys/types.h>
#include <sys/uio.h>
#include <sys/user.h>
#include <sys/wait.h>
#include <unistd.h>
#include <dirent.h>
#include <asm/ptrace.h>

#define LOG(...) do { fprintf(stderr, __VA_ARGS__); fputc('\n', stderr); } while (0)

// ---- process / module lookup -------------------------------------------------

static pid_t find_pid_by_name(const char* name) {
  DIR* d = opendir("/proc");
  if (!d) return -1;
  struct dirent* e;
  pid_t found = -1;
  while ((e = readdir(d))) {
    pid_t pid = atoi(e->d_name);
    if (pid <= 0) continue;
    char path[64], buf[256] = {0};
    snprintf(path, sizeof path, "/proc/%d/cmdline", pid);
    int fd = open(path, O_RDONLY);
    if (fd < 0) continue;
    ssize_t n = read(fd, buf, sizeof buf - 1);
    close(fd);
    if (n <= 0) continue;
    // cmdline is NUL-separated; first token is the process name
    if (strcmp(buf, name) == 0) { found = pid; break; }
  }
  closedir(d);
  return found;
}

// First mapping base address of a module (by path substring) for a given pid;
// pid<0 means /proc/self. Also returns the on-disk path of the matched module.
static uintptr_t module_base(pid_t pid, const char* soname, char* out_path, size_t out_sz) {
  char maps[64];
  if (pid < 0) snprintf(maps, sizeof maps, "/proc/self/maps");
  else snprintf(maps, sizeof maps, "/proc/%d/maps", pid);
  FILE* f = fopen(maps, "r");
  if (!f) return 0;
  char line[512];
  uintptr_t base = 0;
  while (fgets(line, sizeof line, f)) {
    if (!strstr(line, soname)) continue;
    uintptr_t start = (uintptr_t)strtoul(line, NULL, 16);
    base = start;
    if (out_path) {
      char* p = strchr(line, '/');
      if (p) { size_t l = strcspn(p, "\n"); if (l < out_sz) { memcpy(out_path, p, l); out_path[l] = 0; } }
    }
    break;
  }
  fclose(f);
  return base;
}

// Resolve a target-process function address from a local libc/libdl symbol.
static uintptr_t remote_func(pid_t pid, const char* soname, void* local_sym) {
  char lp[256] = {0}, rp[256] = {0};
  uintptr_t lbase = module_base(-1, soname, lp, sizeof lp);
  uintptr_t rbase = module_base(pid, soname, rp, sizeof rp);
  if (!lbase || !rbase) { LOG("cannot find %s (local=%#lx remote=%#lx)", soname, (unsigned long)lbase, (unsigned long)rbase); return 0; }
  return (uintptr_t)local_sym - lbase + rbase;
}

// ---- ptrace helpers ----------------------------------------------------------

static int getregs(pid_t pid, struct pt_regs* r) {
#ifdef PTRACE_GETREGS
  return ptrace(PTRACE_GETREGS, pid, 0, r);
#else
  struct iovec io = { r, sizeof(*r) };
  return ptrace(PTRACE_GETREGSET, pid, 1 /*NT_PRSTATUS*/, &io);
#endif
}
static int setregs(pid_t pid, struct pt_regs* r) {
#ifdef PTRACE_SETREGS
  return ptrace(PTRACE_SETREGS, pid, 0, r);
#else
  struct iovec io = { r, sizeof(*r) };
  return ptrace(PTRACE_SETREGSET, pid, 1, &io);
#endif
}

static void write_mem(pid_t pid, uintptr_t dst, const void* src, size_t len) {
  const long* w = (const long*)src;
  size_t i, words = (len + sizeof(long) - 1) / sizeof(long);
  for (i = 0; i < words; i++)
    ptrace(PTRACE_POKETEXT, pid, (void*)(dst + i * sizeof(long)), (void*)w[i]);
}

// Make the target call fn(args...) and return its r0.
//
// trap_lr points into libg.so's (non-executable) header page: the linker reads
// dlopen's return address to pick the namespace, so this borrows the app's
// namespace; and when fn returns, pc jumps there and faults (SIGSEGV), which
// stops the tracee so we can read r0 — without executing any app code.
// AAPCS: args 0..3 in r0..r3, args 4+ on the stack at [sp], [sp+4], ...
static uintptr_t remote_call(pid_t pid, uintptr_t fn, uintptr_t trap_lr,
                             const uintptr_t* args, int nargs) {
  struct pt_regs regs, saved;
  getregs(pid, &regs);
  saved = regs;

  for (int i = 0; i < nargs && i < 4; i++) regs.uregs[i] = args[i];

  uintptr_t sp = regs.uregs[13];
  int stackn = nargs > 4 ? nargs - 4 : 0;
  if (stackn) {
    sp -= (uintptr_t)stackn * 4;
    sp &= ~7u;  // keep 8-byte alignment
    for (int i = 0; i < stackn; i++) {
      long w = (long)args[4 + i];
      ptrace(PTRACE_POKETEXT, pid, (void*)(sp + i * 4), (void*)w);
    }
  } else {
    sp &= ~7u;
  }
  regs.uregs[13] = sp;
  regs.uregs[14] = trap_lr;               // ARM_lr: return address (fault trap)
  regs.uregs[15] = fn & ~1u;              // ARM_pc: entry (thumb bit cleared)
  if (fn & 1) regs.uregs[16] |= 0x20;     // ARM_cpsr: set Thumb (T) bit
  else        regs.uregs[16] &= ~0x20u;

  setregs(pid, &regs);
  ptrace(PTRACE_CONT, pid, 0, 0);

  int status;
  waitpid(pid, &status, 0);               // stops at trap_lr fault
  getregs(pid, &regs);
  uintptr_t ret = regs.uregs[0];

  setregs(pid, &saved);                   // restore the target exactly
  return ret;
}

// Read a NUL-terminated string out of the target (for dlerror()).
static void read_cstr(pid_t pid, uintptr_t addr, char* out, size_t sz) {
  size_t i = 0;
  while (i + sizeof(long) <= sz) {
    long w = ptrace(PTRACE_PEEKTEXT, pid, (void*)(addr + i), 0);
    memcpy(out + i, &w, sizeof(long));
    for (size_t k = 0; k < sizeof(long); k++) if (out[i + k] == 0) return;
    i += sizeof(long);
  }
  out[sz - 1] = 0;
}

int main(int argc, char** argv) {
  const char* target = NULL;
  const char* sopath = NULL;
  const char* nsmod = "libg.so";  // module whose namespace/address we borrow
  pid_t pid = -1;

  for (int i = 1; i < argc; i++) {
    if (!strcmp(argv[i], "-p") && i + 1 < argc) pid = atoi(argv[++i]);
    else if (!target) target = argv[i];
    else if (!sopath) sopath = argv[i];
    else nsmod = argv[i];
  }
  if (pid < 0 && target) pid = find_pid_by_name(target);
  // if -p was used, the first positional is the .so path
  if (pid >= 0 && !sopath && target) sopath = target;
  if (pid < 0 || !sopath) {
    LOG("usage: inject <process-name|-p pid> <abs-path-to-libmodmenu.so> [ns-module]");
    return 2;
  }
  LOG("target pid=%d so=%s ns=%s", pid, sopath, nsmod);

  uintptr_t r_mmap   = remote_func(pid, "libc.so", (void*)&mmap);
  uintptr_t r_dlopen = remote_func(pid, "libdl.so", (void*)&dlopen);
  uintptr_t r_dlerr  = remote_func(pid, "libdl.so", (void*)&dlerror);
  uintptr_t nsbase   = module_base(pid, nsmod, NULL, 0);
  if (!r_mmap || !r_dlopen || !nsbase) { LOG("symbol/base resolution failed"); return 1; }
  // libg's header page: in-range for the linker's namespace lookup, and
  // non-executable so a "return" here faults cleanly and stops the tracee.
  uintptr_t trap_lr = nsbase;

  if (ptrace(PTRACE_ATTACH, pid, 0, 0) < 0) { perror("PTRACE_ATTACH (need root?)"); return 1; }
  int status; waitpid(pid, &status, 0);

  // 1) allocate a scratch page in the target: mmap(0, 4096, RW, PRIVATE|ANON, -1, 0)
  uintptr_t ma[6] = { 0, 0x1000, PROT_READ | PROT_WRITE,
                      MAP_PRIVATE | MAP_ANONYMOUS, (uintptr_t)-1, 0 };
  uintptr_t scratch = remote_call(pid, r_mmap, trap_lr, ma, 6);
  if ((long)scratch <= 0 && scratch != 0) { LOG("remote mmap failed (%#lx)", (unsigned long)scratch); }
  if ((long)scratch <= 0) { ptrace(PTRACE_DETACH, pid, 0, 0); return 1; }
  LOG("remote scratch @ %#lx", (unsigned long)scratch);

  // 2) write the .so path into the scratch buffer
  char path[256]; size_t pl = strlen(sopath) + 1;
  if (pl > sizeof path) pl = sizeof path;
  memcpy(path, sopath, pl);
  write_mem(pid, scratch, path, pl);

  // 3) remote dlopen(path, RTLD_NOW)
  uintptr_t da[2] = { scratch, RTLD_NOW };
  uintptr_t handle = remote_call(pid, r_dlopen, trap_lr, da, 2);
  LOG("remote dlopen -> %#lx", (unsigned long)handle);
  if (!handle && r_dlerr) {
    uintptr_t err = remote_call(pid, r_dlerr, trap_lr, NULL, 0);
    char msg[256] = {0};
    if (err) read_cstr(pid, err, msg, sizeof msg);
    LOG("dlerror: %s", msg[0] ? msg : "(null)");
  }

  ptrace(PTRACE_DETACH, pid, 0, 0);
  LOG(handle ? "injected OK" : "injection failed");
  return handle ? 0 : 1;
}

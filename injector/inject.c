// Root ptrace .so injector for Android (armeabi-v7a and arm64-v8a).
//
// Attaches to a running process and forces it to dlopen() our overlay, WITHOUT
// modifying any file on disk — so a client with file-integrity/anti-tamper
// checks (which reject a modified libscid_sdk.so) still passes its startup
// verification, and the overlay is loaded into memory afterwards. Must run as
// root (su).
//
// Technique: a shared library mapped into two processes has the same internal
// layout, so func_in_target = local_addr - local_base + target_base. We resolve
// mmap (libc) and dlopen/dlerror (libdl) that way, remote-call mmap for a
// scratch page, write the .so path, remote-call dlopen(path, RTLD_NOW), read the
// handle, restore registers, detach.
//
// Namespace (Android 7+): the linker picks the library namespace from dlopen's
// return address, so we point LR into libg.so's mapping — dlopen then runs in
// the app's namespace and may load from the app's own data dir. That libg page
// is non-executable, so "returning" to it faults and hands control back to us.
//
// Usage: inject <process-name|-p pid> <abs-path-to-overlay.so> [ns-module]

#include <dirent.h>
#include <dlfcn.h>
#include <elf.h>
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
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

#ifndef NT_PRSTATUS
#define NT_PRSTATUS 1
#endif

#define LOG(...) do { fprintf(stderr, __VA_ARGS__); fputc('\n', stderr); } while (0)

#if defined(__aarch64__)
typedef struct user_regs_struct regs_t;
#define REG_ARG(r, i) ((r).regs[i])
#define REG_SP(r)     ((r).sp)
#define REG_PC(r)     ((r).pc)
#define REG_LR(r)     ((r).regs[30])
#define REG_RET(r)    ((r).regs[0])
#define SP_ALIGN(x)   ((x) & ~15UL)
#else
typedef struct pt_regs regs_t;
#define REG_ARG(r, i) ((r).uregs[i])
#define REG_SP(r)     ((r).uregs[13])
#define REG_PC(r)     ((r).uregs[15])
#define REG_LR(r)     ((r).uregs[14])
#define REG_RET(r)    ((r).uregs[0])
#define SP_ALIGN(x)   ((x) & ~7UL)
#endif

// ---- process / module lookup ----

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
    if (strcmp(buf, name) == 0) { found = pid; break; }
  }
  closedir(d);
  return found;
}

static uintptr_t module_base(pid_t pid, const char* soname) {
  char maps[64];
  if (pid < 0) snprintf(maps, sizeof maps, "/proc/self/maps");
  else snprintf(maps, sizeof maps, "/proc/%d/maps", pid);
  FILE* f = fopen(maps, "r");
  if (!f) return 0;
  char line[512];
  uintptr_t base = 0;
  while (fgets(line, sizeof line, f)) {
    if (!strstr(line, soname)) continue;
    base = (uintptr_t)strtoull(line, NULL, 16);
    break;
  }
  fclose(f);
  return base;
}

static pid_t tracer_of(pid_t pid) {
  char p[64];
  snprintf(p, sizeof p, "/proc/%d/status", pid);
  FILE* f = fopen(p, "r");
  if (!f) return 0;
  char line[256];
  pid_t t = 0;
  while (fgets(line, sizeof line, f))
    if (sscanf(line, "TracerPid: %d", &t) == 1) break;
  fclose(f);
  return t;
}

static uintptr_t remote_func(pid_t pid, const char* soname, void* local_sym) {
  uintptr_t lbase = module_base(-1, soname);
  uintptr_t rbase = module_base(pid, soname);
  if (!lbase || !rbase) { LOG("cannot find %s (local=%p remote=%p)", soname, (void*)lbase, (void*)rbase); return 0; }
  return (uintptr_t)local_sym - lbase + rbase;
}

// ---- ptrace helpers ----

static int getregs(pid_t pid, regs_t* r) {
  struct iovec io = { r, sizeof(*r) };
  return ptrace(PTRACE_GETREGSET, pid, (void*)NT_PRSTATUS, &io);
}
static int setregs(pid_t pid, regs_t* r) {
  struct iovec io = { r, sizeof(*r) };
  return ptrace(PTRACE_SETREGSET, pid, (void*)NT_PRSTATUS, &io);
}

static void write_mem(pid_t pid, uintptr_t dst, const void* src, size_t len) {
  const long* w = (const long*)src;
  size_t i, words = (len + sizeof(long) - 1) / sizeof(long);
  for (i = 0; i < words; i++)
    ptrace(PTRACE_POKETEXT, pid, (void*)(dst + i * sizeof(long)), (void*)w[i]);
}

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

// Call fn(args...) in the target; return its result register. LR = trap_lr
// (libg page): sets the dlopen namespace and faults on return so we regain
// control. Up to 6 args (all in registers on both ABIs).
static uintptr_t remote_call(pid_t pid, uintptr_t fn, uintptr_t trap_lr,
                             const uintptr_t* args, int nargs) {
  regs_t regs, saved;
  getregs(pid, &regs);
  saved = regs;
  for (int i = 0; i < nargs && i < 6; i++) REG_ARG(regs, i) = args[i];
  REG_SP(regs) = SP_ALIGN(REG_SP(regs));
  REG_LR(regs) = trap_lr;
#if defined(__arm__)
  if (fn & 1) regs.uregs[16] |= 0x20; else regs.uregs[16] &= ~0x20u;  // CPSR Thumb bit
  REG_PC(regs) = fn & ~1u;
#else
  REG_PC(regs) = fn;
#endif
  setregs(pid, &regs);
  ptrace(PTRACE_CONT, pid, 0, 0);
  int status;
  waitpid(pid, &status, 0);
  getregs(pid, &regs);
  uintptr_t ret = REG_RET(regs);
  setregs(pid, &saved);
  return ret;
}

int main(int argc, char** argv) {
  const char* target = NULL;
  const char* sopath = NULL;
  const char* nsmod = "libg.so";
  pid_t pid = -1;
  for (int i = 1; i < argc; i++) {
    if (!strcmp(argv[i], "-p") && i + 1 < argc) pid = atoi(argv[++i]);
    else if (!target) target = argv[i];
    else if (!sopath) sopath = argv[i];
    else nsmod = argv[i];
  }
  if (pid < 0 && target) pid = find_pid_by_name(target);
  if (pid >= 0 && !sopath && target) sopath = target;
  if (pid < 0 || !sopath) { LOG("usage: inject <process-name|-p pid> <abs .so> [ns-module]"); return 2; }
  LOG("inject uid=%d pid=%d so=%s ns=%s", (int)getuid(), pid, sopath, nsmod);

  uintptr_t r_mmap   = remote_func(pid, "libc.so", (void*)&mmap);
  uintptr_t r_dlopen = remote_func(pid, "libdl.so", (void*)&dlopen);
  uintptr_t r_dlerr  = remote_func(pid, "libdl.so", (void*)&dlerror);
  uintptr_t nsbase   = module_base(pid, nsmod);
  if (!r_mmap || !r_dlopen || !nsbase) { LOG("symbol/base resolution failed (r_mmap=%p r_dlopen=%p ns=%p)",
                                             (void*)r_mmap, (void*)r_dlopen, (void*)nsbase); return 1; }
  uintptr_t trap_lr = nsbase;  // libg header page: in-namespace + non-exec trap

  // Anti-debug: the game self-traces (a child ptraces the main process), so no
  // one else can attach. Race it: repeatedly kill the tracer and immediately
  // try to attach, hoping to win the gap before it re-traces.
  pid_t tr0 = tracer_of(pid);
  LOG("TracerPid of %d = %d", pid, tr0);
  if (tr0 > 0) {
    char tc[128] = {0}, cp[64];
    snprintf(cp, sizeof cp, "/proc/%d/cmdline", tr0);
    int cf = open(cp, O_RDONLY);
    if (cf >= 0) { ssize_t n = read(cf, tc, sizeof tc - 1); (void)n; close(cf); }
    LOG("tracer %d cmdline='%s' (disguised anti-debug)", tr0, tc);
  }
  int attached = 0;
  for (int attempt = 0; attempt < 40 && !attached; attempt++) {
    pid_t tr = tracer_of(pid);
    if (tr > 0) { kill(tr, SIGKILL); usleep(2000); }
    if (ptrace(PTRACE_ATTACH, pid, 0, 0) == 0) { attached = 1; break; }
    usleep(5000);
  }
  if (!attached) {
    LOG("PTRACE_ATTACH failed after retries: %s (tracer=%d)", strerror(errno), tracer_of(pid));
    // Fall back to testing the no-ptrace path: /proc/pid/mem uses
    // ptrace_may_access (passes for root) and never occupies the tracer slot.
    char mp[64]; snprintf(mp, sizeof mp, "/proc/%d/mem", pid);
    int mfd = open(mp, O_RDWR);
    if (mfd < 0) { LOG("open %s: %s", mp, strerror(errno)); return 1; }
    unsigned long val = 0;
    if (pread(mfd, &val, sizeof val, (off_t)nsbase) == (ssize_t)sizeof val) {
      LOG("/proc/mem READ ok @%p = 0x%lx", (void*)nsbase, val);
      ssize_t w = pwrite(mfd, &val, sizeof val, (off_t)nsbase);  // non-destructive
      LOG("/proc/mem WRITE %s", w == (ssize_t)sizeof val ? "ok" : strerror(errno));
      LOG("=> no-ptrace memory injection is viable");
    } else {
      LOG("/proc/mem READ failed: %s => memory path also blocked (kernel-level)", strerror(errno));
    }
    close(mfd);
    return 1;
  }
  int status; waitpid(pid, &status, 0);

  uintptr_t ma[6] = { 0, 0x1000, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, (uintptr_t)-1, 0 };
  uintptr_t scratch = remote_call(pid, r_mmap, trap_lr, ma, 6);
  if ((long)scratch <= 0) { LOG("remote mmap failed (%p)", (void*)scratch); ptrace(PTRACE_DETACH, pid, 0, 0); return 1; }
  LOG("remote scratch @ %p", (void*)scratch);

  char path[512]; size_t pl = strlen(sopath) + 1;
  if (pl > sizeof path) pl = sizeof path;
  memcpy(path, sopath, pl);
  write_mem(pid, scratch, path, pl);

  uintptr_t da[2] = { scratch, RTLD_NOW };
  uintptr_t handle = remote_call(pid, r_dlopen, trap_lr, da, 2);
  LOG("remote dlopen -> %p", (void*)handle);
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

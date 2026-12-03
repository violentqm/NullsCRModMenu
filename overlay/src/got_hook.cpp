#include "got_hook.h"

#include <dlfcn.h>
#include <elf.h>
#include <link.h>
#include <sys/mman.h>
#include <unistd.h>

#include <cstdio>
#include <cstring>
#include <string>

#include <android/log.h>
extern "C" void ORoyaleFileLog(const char*);  // defined in overlay.cpp
#define LOGI(...)                                                       \
  do {                                                                  \
    char _b[256];                                                       \
    snprintf(_b, sizeof _b, __VA_ARGS__);                               \
    __android_log_print(ANDROID_LOG_INFO, "ORoyaleOverlay", "%s", _b);  \
    ORoyaleFileLog(_b);                                                 \
  } while (0)
#define LOGW(...) LOGI(__VA_ARGS__)

// Works for armeabi-v7a (ELF32, REL, R_ARM_*) and arm64-v8a (ELF64, RELA,
// R_AARCH64_*). The dynamic linker fills these GOT slots; we rewrite the one
// that resolves `symbol` so callers land in our replacement.
namespace gothook {
namespace {

#if defined(__aarch64__)
using Rel_t = Elf64_Rela;              // arm64 PLT/GOT relocs are RELA
constexpr bool kIsRela = true;
constexpr int kJUMP_SLOT = 1026;       // R_AARCH64_JUMP_SLOT
constexpr int kGLOB_DAT = 1025;        // R_AARCH64_GLOB_DAT
constexpr int kABS = 257;              // R_AARCH64_ABS64
#define R_SYM(info) ELF64_R_SYM(info)
#define R_TYPE(info) ELF64_R_TYPE(info)
#else
using Rel_t = Elf32_Rel;               // arm32 PLT/GOT relocs are REL
constexpr bool kIsRela = false;
constexpr int kJUMP_SLOT = 22;         // R_ARM_JUMP_SLOT
constexpr int kGLOB_DAT = 21;          // R_ARM_GLOB_DAT
constexpr int kABS = 2;                // R_ARM_ABS32
#define R_SYM(info) ELF32_R_SYM(info)
#define R_TYPE(info) ELF32_R_TYPE(info)
#endif

struct DynInfo {
  const char* strtab = nullptr;
  const ElfW(Sym)* symtab = nullptr;
  const Rel_t* jmprel = nullptr;
  size_t jmprelsz = 0;
  const Rel_t* rel = nullptr;           // DT_REL (32) / DT_RELA (64)
  size_t relsz = 0;
};

uintptr_t Fix(uintptr_t base, uintptr_t val) { return val < base ? base + val : val; }

bool ReadDynamic(const ElfW(Phdr) * phdr, int phnum, uintptr_t base, DynInfo* out) {
  const ElfW(Dyn)* dyn = nullptr;
  for (int i = 0; i < phnum; ++i)
    if (phdr[i].p_type == PT_DYNAMIC) {
      dyn = reinterpret_cast<const ElfW(Dyn)*>(base + phdr[i].p_vaddr);
      break;
    }
  if (!dyn) return false;
  for (; dyn->d_tag != DT_NULL; ++dyn) {
    uintptr_t v = dyn->d_un.d_ptr;
    switch (dyn->d_tag) {
      case DT_STRTAB: out->strtab = reinterpret_cast<const char*>(Fix(base, v)); break;
      case DT_SYMTAB: out->symtab = reinterpret_cast<const ElfW(Sym)*>(Fix(base, v)); break;
      case DT_JMPREL: out->jmprel = reinterpret_cast<const Rel_t*>(Fix(base, v)); break;
      case DT_PLTRELSZ: out->jmprelsz = v; break;
#if defined(__aarch64__)
      case DT_RELA: out->rel = reinterpret_cast<const Rel_t*>(Fix(base, v)); break;
      case DT_RELASZ: out->relsz = v; break;
#else
      case DT_REL: out->rel = reinterpret_cast<const Rel_t*>(Fix(base, v)); break;
      case DT_RELSZ: out->relsz = v; break;
#endif
      default: break;
    }
  }
  return out->strtab && out->symtab;
}

int PatchRelTable(const Rel_t* table, size_t size_bytes, uintptr_t base,
                  const DynInfo& di, const char* symbol, void* replacement,
                  void** out_original) {
  if (!table || size_bytes == 0) return 0;
  int n = 0;
  size_t count = size_bytes / sizeof(Rel_t);
  for (size_t i = 0; i < count; ++i) {
    const Rel_t& r = table[i];
    int type = R_TYPE(r.r_info);
    if (type != kJUMP_SLOT && type != kGLOB_DAT && type != kABS) continue;
    uint32_t sym = R_SYM(r.r_info);
    const char* name = di.strtab + di.symtab[sym].st_name;
    if (std::strcmp(name, symbol) != 0) continue;

    void** slot = reinterpret_cast<void**>(base + r.r_offset);
    if (out_original && *out_original == nullptr && *slot != replacement)
      *out_original = *slot;

    uintptr_t page = reinterpret_cast<uintptr_t>(slot) & ~(uintptr_t)(getpagesize() - 1);
    if (mprotect(reinterpret_cast<void*>(page), getpagesize(), PROT_READ | PROT_WRITE) != 0) {
      LOGW("mprotect failed for slot %p", slot);
      continue;
    }
    if (*slot != replacement) { *slot = replacement; ++n; }
  }
  return n;
}

struct Ctx {
  const char* symbol;
  void* replacement;
  void** out_original;
  const char* skip;
  int total;
};

int IterCb(struct dl_phdr_info* info, size_t, void* data) {
  Ctx* c = static_cast<Ctx*>(data);
  const char* name = info->dlpi_name ? info->dlpi_name : "";
  if (name[0] == '\0') return 0;
  if (c->skip && std::strstr(name, c->skip)) return 0;

  DynInfo di;
  uintptr_t base = info->dlpi_addr;
  if (!ReadDynamic(info->dlpi_phdr, info->dlpi_phnum, base, &di)) return 0;

  int n = PatchRelTable(di.jmprel, di.jmprelsz, base, di, c->symbol, c->replacement, c->out_original);
  n += PatchRelTable(di.rel, di.relsz, base, di, c->symbol, c->replacement, c->out_original);
  if (n > 0) { LOGI("hooked %s: %d slot(s) in %s", c->symbol, n, name); c->total += n; }
  return 0;
}

}  // namespace

int HookAllModules(const char* symbol, void* replacement, void** out_original,
                   const char* skip_soname_substr) {
  if (out_original && *out_original == nullptr) {
    void* real = dlsym(RTLD_NEXT, symbol);
    if (!real) real = dlsym(RTLD_DEFAULT, symbol);
    if (real) *out_original = real;
  }
  Ctx c{symbol, replacement, out_original, skip_soname_substr, 0};
  dl_iterate_phdr(IterCb, &c);
  return c.total;
}

}  // namespace gothook

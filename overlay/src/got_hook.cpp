#include "got_hook.h"

#include <dlfcn.h>
#include <elf.h>
#include <link.h>
#include <sys/mman.h>
#include <unistd.h>

#include <cstdio>
#include <cstring>
#include <set>
#include <string>

#include <android/log.h>
#define LOGI(...) __android_log_print(ANDROID_LOG_INFO, "ORoyaleOverlay", __VA_ARGS__)
#define LOGW(...) __android_log_print(ANDROID_LOG_WARN, "ORoyaleOverlay", __VA_ARGS__)

namespace gothook {
namespace {

// R_ARM relocation types that put a resolved symbol address into a word.
constexpr int kR_ARM_ABS32 = 2;
constexpr int kR_ARM_GLOB_DAT = 21;
constexpr int kR_ARM_JUMP_SLOT = 22;

struct DynInfo {
  const char* strtab = nullptr;
  const Elf32_Sym* symtab = nullptr;
  const Elf32_Rel* jmprel = nullptr;
  size_t jmprelsz = 0;
  const Elf32_Rel* rel = nullptr;
  size_t relsz = 0;
};

// On Android, DT_* pointer entries are sometimes stored as link-time (0-based)
// offsets and sometimes already biased to the load address. Normalize.
uintptr_t Fix(uintptr_t base, uintptr_t val) {
  return val < base ? base + val : val;
}

bool ReadDynamic(const ElfW(Phdr) * phdr, int phnum, uintptr_t base, DynInfo* out) {
  const ElfW(Dyn)* dyn = nullptr;
  for (int i = 0; i < phnum; ++i) {
    if (phdr[i].p_type == PT_DYNAMIC) {
      dyn = reinterpret_cast<const ElfW(Dyn)*>(base + phdr[i].p_vaddr);
      break;
    }
  }
  if (!dyn) return false;
  for (; dyn->d_tag != DT_NULL; ++dyn) {
    uintptr_t v = dyn->d_un.d_ptr;
    switch (dyn->d_tag) {
      case DT_STRTAB: out->strtab = reinterpret_cast<const char*>(Fix(base, v)); break;
      case DT_SYMTAB: out->symtab = reinterpret_cast<const Elf32_Sym*>(Fix(base, v)); break;
      case DT_JMPREL: out->jmprel = reinterpret_cast<const Elf32_Rel*>(Fix(base, v)); break;
      case DT_PLTRELSZ: out->jmprelsz = v; break;
      case DT_REL: out->rel = reinterpret_cast<const Elf32_Rel*>(Fix(base, v)); break;
      case DT_RELSZ: out->relsz = v; break;
      default: break;
    }
  }
  return out->strtab && out->symtab;
}

// Rewrite matching slots in one relocation table. Returns count written.
int PatchRelTable(const Elf32_Rel* table, size_t size_bytes, uintptr_t base,
                  const DynInfo& di, const char* symbol, void* replacement,
                  void** out_original) {
  if (!table || size_bytes == 0) return 0;
  int n = 0;
  size_t count = size_bytes / sizeof(Elf32_Rel);
  for (size_t i = 0; i < count; ++i) {
    const Elf32_Rel& r = table[i];
    int type = ELF32_R_TYPE(r.r_info);
    if (type != kR_ARM_JUMP_SLOT && type != kR_ARM_GLOB_DAT && type != kR_ARM_ABS32)
      continue;
    uint32_t sym = ELF32_R_SYM(r.r_info);
    const char* name = di.strtab + di.symtab[sym].st_name;
    if (std::strcmp(name, symbol) != 0) continue;

    void** slot = reinterpret_cast<void**>(base + r.r_offset);
    if (out_original && *out_original == nullptr && *slot != replacement)
      *out_original = *slot;

    // Make the page writable (PLT/GOT often sits in a read-only page).
    uintptr_t page = reinterpret_cast<uintptr_t>(slot) & ~(getpagesize() - 1);
    if (mprotect(reinterpret_cast<void*>(page), getpagesize(),
                 PROT_READ | PROT_WRITE) != 0) {
      LOGW("mprotect failed for slot %p", slot);
      continue;
    }
    if (*slot != replacement) {
      *slot = replacement;
      ++n;
    }
  }
  return n;
}

struct Ctx {
  const char* symbol;
  void* replacement;
  void** out_original;
  const char* skip;
  std::set<std::string>* seen;
  int total;
};

int IterCb(struct dl_phdr_info* info, size_t, void* data) {
  Ctx* c = static_cast<Ctx*>(data);
  const char* name = info->dlpi_name ? info->dlpi_name : "";
  if (name[0] == '\0') return 0;  // the main executable; skip
  if (c->skip && std::strstr(name, c->skip)) return 0;

  DynInfo di;
  uintptr_t base = info->dlpi_addr;  // load bias
  if (!ReadDynamic(info->dlpi_phdr, info->dlpi_phnum, base, &di)) return 0;

  int n = 0;
  n += PatchRelTable(di.jmprel, di.jmprelsz, base, di, c->symbol, c->replacement,
                     c->out_original);
  n += PatchRelTable(di.rel, di.relsz, base, di, c->symbol, c->replacement,
                     c->out_original);
  if (n > 0) {
    LOGI("hooked %s: %d slot(s) in %s", c->symbol, n, name);
    c->total += n;
  }
  return 0;
}

}  // namespace

int HookAllModules(const char* symbol, void* replacement, void** out_original,
                   const char* skip_soname_substr) {
  // Fallback: make sure we have the real address even if nothing is hooked yet.
  if (out_original && *out_original == nullptr) {
    void* real = dlsym(RTLD_NEXT, symbol);
    if (!real) real = dlsym(RTLD_DEFAULT, symbol);
    if (real) *out_original = real;
  }
  Ctx c{symbol, replacement, out_original, skip_soname_substr, nullptr, 0};
  dl_iterate_phdr(IterCb, &c);
  return c.total;
}

}  // namespace gothook

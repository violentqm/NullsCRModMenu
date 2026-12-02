// GOT/PLT hooking for 32-bit ARM Android ELFs.
//
// We cannot patch the game or the Flutter engine's rendering code directly, so
// instead we rewrite the imported-symbol slots (the GOT entries filled in by
// the dynamic linker) of every already-loaded module. When a module calls, say,
// eglSwapBuffers() through its PLT, the call lands in our replacement instead of
// the libEGL original, and our replacement calls the real function afterwards.
//
// This needs no code patching and no inline-hook engine, so it is the most
// portable way to intercept a libc/libEGL export process-wide.
#pragma once
#include <cstdint>

namespace gothook {

// Replace every GOT/PLT slot that resolves to `symbol` with `replacement`,
// across all currently-loaded, file-backed shared objects (optionally skipping
// one module by soname substring, e.g. our own library).
//
// Returns the number of slots rewritten. The first time a given symbol is
// hooked, *out_original is set to the real resolved address of the symbol so
// the caller can chain to it. Safe to call repeatedly as new libraries load.
int HookAllModules(const char* symbol, void* replacement, void** out_original,
                   const char* skip_soname_substr);

}  // namespace gothook

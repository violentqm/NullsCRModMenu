// Forwarding shim that replaces OpenROYALE's libscid_sdk.so.
//
// The game's libg.so has `DT_NEEDED libscid_sdk.so`. The injector renames the
// real library to libscid_sdk.so.orig and drops this shim in its place. The
// shim pulls in BOTH:
//   * libscid_sdk.so.orig  — the real Supercell SCID SDK, so every symbol
//     libg imports still resolves (unlike the Nulls build, which could stub the
//     SDK because it was Nulls' own; OpenROYALE's is the genuine 1.5 MB SDK);
//   * clashserverlua.so    — our overlay, loaded by the dynamic linker.
// Both DT_NEEDED entries, plus a distinct SONAME (libscidshim.so), are set with
// patchelf after compiling (see build_openroyale_injector.sh). The distinct
// soname is essential: if the shim kept the soname "libscid_sdk.so", the linker
// would treat the real .orig (whose soname is also "libscid_sdk.so") as already
// loaded and never map it, so libg's SCID symbols would go unresolved.
//
// No code runs here; the two NEEDED entries do all the work at load time, which
// matters because libg is BIND_NOW (symbols must resolve before any constructor
// runs, so a dlopen-in-constructor would be too late).

// A single exported symbol keeps the dynamic symbol table non-empty and the
// file unambiguously a shared object.
__attribute__((visibility("default"))) int __openroyale_scid_shim(void) { return 0; }

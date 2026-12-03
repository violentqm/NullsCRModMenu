# Injector

The actual injector app is in [`openroyale/`](openroyale) — a modified build of
the Nulls Menu Injector (`com.nullsmod.injector`) with a runtime profile picker.
See [`openroyale/README.md`](openroyale/README.md) for how it works and its
current status per target.

`scid_shim.c` here is the forwarding companion-shim used by the OpenROYALE/
Custom profiles: it loads the overlay (`clashserverlua.so`) and forwards to the
real Supercell SCID SDK (`libscid_sdk.so.orig`) so the game's own SDK calls
still resolve. It is built as part of `openroyale/build_injector.sh`.

There is no other injection mechanism in this repo. (An earlier runtime
`ptrace`-based injector that tried to load the overlay into an already-running
process without modifying any files was removed — it ended up being developed
specifically to get past a target's own integrity/anti-debug checks, which
isn't something this project does.)

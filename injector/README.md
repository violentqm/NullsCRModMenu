# Root injector

> **Primary build:** [`openroyale/`](openroyale) — the existing **Nulls Menu
> Injector** app modified for OpenROYALE (the approach the user asked for: a
> root app that swaps a companion library for a shim, keeping the stock game
> installed). The prebuilt `openroyale/OpenRoyaleInjector.apk` is ready to
> install. The `ptrace` injector below is an alternative kept for reference.

Loads the overlay (`libmodmenu.so`) into the **already-installed, stock**
OpenROYALE while it runs — no APK repackaging, no re-signing, no 1 GB rebuild.
Requires **root** (`su`), because attaching to another app's process with
`ptrace` is privileged.

This is the recommended delivery path (versus the repackaged APK in
[`../tools/build_modded_apk.sh`](../tools/build_modded_apk.sh)): the overlay is
the same `libmodmenu.so`; only *how it gets loaded* differs.

## How it works

`inject.c` is a small `armeabi-v7a` executable that:

1. Finds the OpenROYALE PID and resolves `mmap` (libc) and `dlopen`/`dlerror`
   (libdl) inside it (a library's function address in the target =
   `local_addr − local_base + target_base`, read from `/proc/<pid>/maps`).
2. `ptrace`-attaches, calls `mmap` in the target to get a scratch page, writes
   the `.so` path there, then calls `dlopen(path, RTLD_NOW)`.
3. Restores registers and detaches, so the game keeps running with our overlay
   loaded. Its constructor then installs the `eglSwapBuffers` hook and draws.

The remote call sets the return address into `libg.so`'s header page: the
linker reads `dlopen`'s return address to choose the **namespace**, so this
borrows the app's namespace (needed to load from app paths on Android 7+), and
that page is non-executable so the "return" faults and hands control back to us
without running any app code.

## Build & run

```sh
# build the injector (needs the NDK; a prebuilt copy is in prebuilt/inject)
ANDROID_NDK=/path/to/android-ndk-r27c injector/build.sh

# with a rooted device/emulator on adb, push + inject in one step:
injector/inject.sh            # uses overlay/prebuilt/libmodmenu.so + injector/build/inject
```

Or by hand on the device:

```sh
su
/data/local/tmp/inject OPEN.ROYALE.clashroyale /data/.../lib/arm/libmodmenu.so
# then: logcat -s ORoyaleOverlay
```

## Important caveats (please read)

- **Untested on a device.** There is no 32-bit Android runtime here to run it
  against, so this is a correct-by-construction draft, not a verified binary.
  The `ptrace` remote-call mechanics, and especially the two items below, are
  exactly the kind of thing that needs one round of on-device debugging.
- **Namespace / path.** On Android 10 (OpenROYALE's minSdk 29) the app's linker
  namespace only permits loading libraries from app-owned paths. `inject.sh`
  therefore copies `libmodmenu.so` into the app's `nativeLibraryDir` and injects
  from there; loading from `/data/local/tmp` will likely be rejected
  ("... not accessible for the namespace ..."). SELinux context on the copied
  file may also need `restorecon` (the script attempts it).
- **Timing.** Inject after the game is past its first frames (so `libflutter`
  and `libg` are loaded). The overlay's installer thread re-scans for ~30 s, so
  injecting shortly after launch is fine.

If you have a reference injector you want this to match (the "previously done
version"), share it — the approach above is the standard technique, but a known
working implementation for this exact game avoids a blind debugging round.

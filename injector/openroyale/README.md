# OpenROYALE Menu Injector (modified from the Nulls injector)

`OpenRoyaleInjector.apk` is the existing **Nulls Menu Injector** app
(`com.nullsmod.injector`) modified for OpenROYALE — not a new injector. It keeps
the reference app's root mechanism and UI and changes only what OpenROYALE needs.

## How it works (unchanged from the reference)

It's a small root app. You type the target package, tap **Inject menu**, and it
runs a `su` shell script against the installed game:

1. `pm path <pkg>` → the app's `base.apk`, hence its extracted native lib dir
   (`/data/app/.../<pkg>-xxx/lib/arm`).
2. Backs up the real `libscid_sdk.so` → `libscid_sdk.so.orig` (once).
3. Copies our overlay to `.../lib/arm/clashserverlua.so` and a **shim** over
   `.../lib/arm/libscid_sdk.so`, fixes owner/perms/SELinux context, and
   `am force-stop`s the game so it reloads.

The game's `libg.so` has `DT_NEEDED libscid_sdk.so`, so on next launch the linker
loads our shim, which pulls in the overlay (and the real SDK). The overlay's
constructor installs the `eglSwapBuffers` hook and draws (see
[`../../docs/ARCHITECTURE.md`](../../docs/ARCHITECTURE.md)).

## What was changed for OpenROYALE

| Reference (Nulls, arm64) | OpenROYALE (this build, arm32) |
|---|---|
| `assets/clashserverlua.so` = arm64 Nulls menu | our **armeabi-v7a overlay** |
| `assets/libscid_sdk.so` = arm64 stub of Nulls' own SDK | arm32 **forwarding shim** (soname `libscidshim.so`, `DT_NEEDED` `libscid_sdk.so.orig` + `clashserverlua.so`) |
| paths `/lib/arm64`, `/arm64` | `/lib/arm`, `/arm` |
| version check vs `lib/arm64-v8a/libg.so`, CRC `0x83a8e87b` | `lib/armeabi-v7a/libg.so`, CRC `0x3ed08af6` (OpenROYALE stock) |
| update URL `…/patched/lib/arm64-v8a/` | `…/overlay/prebuilt/openroyale/` |

**Why a forwarding shim, not a stub:** the Nulls shim could *stub* `libscid_sdk.so`
because it was Nulls' own SDK. OpenROYALE's is the genuine 1.5 MB Supercell SCID
SDK that `libg.so` imports real symbols from, so the shim instead forwards to the
real library (kept as `.orig`). It needs a **distinct soname** or the linker would
treat the `.orig` (same soname) as already-loaded and never map it.

## Use it

1. Root required (Magisk etc.). Install `OpenRoyaleInjector.apk` (new signing key).
2. Open it, enter `OPEN.ROYALE.clashroyale`, tap **Inject menu**, grant root.
3. Launch OpenROYALE. The overlay banner should appear once it's rendering.
   - The version-check dialog can be bypassed ("inject anyway") if the stock
     libg CRC differs from the one baked in.

## Rebuild

`build_injector.sh` reproduces the APK from the reference one (needs the NDK,
google/smali fat jars, and apksig). See the header of that script for env vars.

## Status — read this

**Untested on a device.** There's no 32-bit Android here to run it on. The
mechanism mirrors the reference injector (which works for Nulls) with the arm32
+ forwarding-shim adaptation, and every piece is built and signed correctly, but
the linker's handling of the forwarding shim and the overlay's live rendering
have **not** been verified on hardware. Expect one round of on-device debugging
via `adb logcat -s ORoyaleOverlay` (overlay) and the injector's on-screen log.
Likely first things to check if it doesn't work: whether the shim loads without
breaking `libg`'s SCID symbol resolution, and SELinux context on the copied
files.

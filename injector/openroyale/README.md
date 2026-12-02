# Menu Injector (multi-target, root)

`OpenRoyaleInjector.apk` is the Nulls injector app (`com.nullsmod.injector`)
with a runtime **profile picker**, so one build injects the overlay into several
games. The injection mechanism is unchanged from the original; only the
hardcoded target was made dynamic.

## Profiles

Four buttons select a profile; the package box below is always editable. The
**ABI is detected from the installed game** at inject time (by which
`lib/<abi>/libg.so` exists), and the matching binaries go into that dir — so it
works whether the game is 32-bit (`lib/arm`) or 64-bit (`lib/arm64`).

| Button | Menu installed | ABI | Default package |
|---|---|---|---|
| **OpenROYALE** | our overlay (ships arm + arm64) | auto | `OPEN.ROYALE.clashroyale` |
| **Nulls** | Nulls menu (reference build) | arm64 | `nullsroyale.rel.free` |
| **Nulls v2** | Nulls menu (this repo's patched build) | arm64 | `nullsroyale.rel.free` |
| **Custom** | our overlay (OpenROYALE menu) | auto | *(you type it)* |

So **other packages of the same modded server** work: pick a profile, type the
package, Inject. The **Custom** profile uses the OpenROYALE menu with whatever
package you enter. The package box is also editable under the other profiles, so
a rebuild under a different package name still works.

The libg **version/CRC is only logged, never enforced** — any build/version of a
given game injects without a mismatch prompt.

## Two injection methods (auto-selected)

- **OpenROYALE / Custom → runtime `ptrace` injection.** This client has
  integrity protection that rejects a modified `libscid_sdk.so` (an obfuscated
  `gfsqezd.aj` exception at startup), so the file-swap can't be used. Instead,
  **launch the game first**, then tap **Inject menu**: the app attaches to the
  live process and loads the overlay into memory, modifying no existing lib
  (the overlay is dropped into the app's lib dir but `libscid_sdk.so` is left
  untouched). Per-session — re-inject after each game restart. Best-effort vs
  anti-tamper; may still be caught by anti-debug / runtime memory scans.
- **Nulls / Nulls v2 → companion-shim file swap** (below). Nulls has no such
  check, so the shim approach works and persists.

## How it works (companion-shim, Nulls)

With root it runs a `su` script against the installed game: back up the real
`libscid_sdk.so` → `.orig` (once), drop the menu as `.../lib/<abi>/clashserverlua.so`
and a shim over `.../lib/<abi>/libscid_sdk.so`, fix owner/perms/SELinux context,
and `am force-stop`. `libg.so` has `DT_NEEDED libscid_sdk.so`, so next launch
loads the shim, which side-loads the menu.

- **OpenROYALE shim** forwards to the real SDK (`.orig`) and has a distinct
  soname (`libscidshim.so`) — OpenROYALE's `libscid_sdk.so` is the genuine
  Supercell SDK, so it can't be stubbed. (`injector/scid_shim.c`)
- **Nulls shim** is the reference app's stub (Nulls' SDK is its own).

There's also **Remove** (restores `.orig`, deletes the menu), **Open game**, and
**Get crash log** — after a crash, it collects the overlay log, the crash
buffer, native-crash lines and the newest tombstone into
`/sdcard/Download/OpenRoyaleCrash.txt` (and shows a tail), so it can be shared.

The overlay binds its rendering to the single GL context it initializes on and
passes every other swap straight through — the game presents from more than one
context/thread, and ImGui's GL state can't be shared across them.

## Use it

1. Root required. Install `OpenRoyaleInjector.apk` (new signing key — uninstall
   any previous build of this injector first).
2. Open it, tap a profile (or **Custom** and type a package), tap **Inject menu**,
   grant root, launch the game.

## Rebuild

Source is `src/com/nullsmod/injector/MainActivity.java`. `build_injector.sh`
compiles it, bundles the five payloads (built/extracted from `overlay/`, this
repo's patched menu, and the reference APK), reuses the reference manifest +
resources, and signs. See the script header for the env vars (NDK, `android.jar`,
a recent `r8.jar` for D8, apksig, and the reference `REF_APK`).

## Status — read this

**Untested on a device** (no 32-bit Android runtime here). The APK builds, signs
and verifies, the dex is valid, and the mechanism mirrors the reference injector
that works for Nulls. The OpenROYALE path specifically (arm32 + the forwarding
shim's interaction with `libg`'s SCID symbols, and SELinux context on the copied
files) still needs one on-device check — `adb logcat -s ORoyaleOverlay` for the
overlay, plus the injector's on-screen log.

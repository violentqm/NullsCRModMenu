# OpenROYALE overlay

A from-scratch Dear ImGui overlay injected into **OpenROYALE** (`OPEN.ROYALE.clashroyale`).

This is **not** a port of the Nulls menu. OpenROYALE has no ImGui mod menu to
patch — it is the genuine Supercell Clash Royale client (Titan engine `libg.so`
+ a Flutter frontend `libapp.so`) repackaged against a private server, with the
actual "mods" living server-side. So instead of editing an existing menu, this
builds and injects a brand-new overlay. See [`../docs/ARCHITECTURE.md`](../docs/ARCHITECTURE.md)
for the full reverse-engineering writeup and the reasoning behind every choice.

## Status

| Milestone | State |
|---|---|
| **M1 — injection + rendering** | Built. Compiles to `armeabi-v7a`, injects via a `DT_NEEDED` hijack of `libg.so`, repackages + signs. Draws an ImGui HUD banner each frame. **Not yet verified on a device** (no 32-bit Android runtime available to the author). |
| **M2 — touch input** | Designed, not built. Needs an inline hook on Flutter's pointer dispatch (Dobby is vendored for this). Until then the overlay is display-only — you can see it, not touch it. |
| **M3 — features** | Not started. What a *client* overlay can actually do here is limited (see Architecture → "What an overlay can and cannot do"), because OpenROYALE's mods are server-authoritative. |

## Build the overlay library (needs the NDK)

```sh
ANDROID_NDK=/path/to/android-ndk-r27c overlay/build.sh
# -> overlay/build/libmodmenu.so   (armeabi-v7a, API 23+)
```

A prebuilt copy is committed at `overlay/prebuilt/libmodmenu.so`, so you can
produce a modded APK without the NDK.

## Load the overlay

Two ways to get `libmodmenu.so` into the game:

**A. Root injector (recommended)** — keep the stock app installed and inject at
runtime; no repackaging, no re-signing, no 1 GB rebuild. Needs a rooted device.
See [`../injector/`](../injector):

```sh
injector/inject.sh            # pushes overlay + injector and injects via su over adb
```

**B. Repackaged APK** — bake the overlay into a re-signed APK:

```sh
tools/build_modded_apk.sh  OpenROYALE.apk  OpenROYALE.modded.apk
```

Needs only `python3`, `java`, `keytool`, `unzip`. The output is re-signed with a
new key, so **uninstall the original OpenROYALE first**, and it is ~1 GB — the
root injector avoids that.

## Layout

- `src/overlay.cpp` — constructor, hook installer thread, the `eglSwapBuffers` hook, ImGui frame + HUD.
- `src/got_hook.{h,cpp}` — ARM32 GOT/PLT hooking (rewrites imported-symbol slots process-wide).
- `third_party/imgui/` — Dear ImGui 1.91.5 (core + GLES3 backend).
- `build.sh` — cross-compile the library with the NDK.
- `prebuilt/libmodmenu.so` — prebuilt `armeabi-v7a` library.

Injection, repackaging and signing tools live in [`../tools/`](../tools):
`inject_overlay.py`, `repackage_apk.py`, `SignApk.java`, `VerifyApk.java`,
and the end-to-end `build_modded_apk.sh`.

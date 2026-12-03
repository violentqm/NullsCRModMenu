# OpenROYALE overlay — architecture & reverse-engineering notes

This documents how the OpenROYALE overlay works and why, including what has
been verified and what has not. It is deliberately explicit about the untested
parts, because the author has no 32-bit Android device/emulator to run it on.

## 1. What OpenROYALE is

OpenROYALE (`OPEN.ROYALE.clashroyale`) is **not** a Nulls-style mod. Inspecting
the 1.01 GB APK (14,440 entries) shows it is the genuine Supercell Clash Royale
client, repackaged to talk to a private server:

- Application class `com.supercell.titan.TitanApplication`; Supercell ID / squad
  / KhaosLink components throughout.
- Game engine: `libg.so` (26 MB, Titan) + `libsupercell_clashroyale.so`.
- Frontend: `libapp.so` is a genuine **Flutter / Dart AOT snapshot**
  (`_kDartVmSnapshotInstructions`, …) running the Supercell ID/shop/account UI.
- **`armeabi-v7a` only** (32-bit ARM); minSdk 29, targetSdk 36.

Consequences that shape everything else:

- There is **no ImGui `clashserverlua.so`** and no client-side cheat menu. The
  Nulls patch (byte-patching an existing ImGui overlay) has nothing to target
  here, which is why this is a ground-up overlay instead of a port.
- **Both `libg.so` and `libflutter.so` import `eglSwapBuffers` via the PLT.**
  (`readelf --dyn-syms` shows nothing for `libg.so` because its section headers
  are stripped; parsing the dynamic segment's relocations reveals ~530 imports
  including `eglSwapBuffers`, `eglCreateWindowSurface`, `eglMakeCurrent`.) The
  game presents its own window surface, so the overlay GOT-hooks `eglSwapBuffers`
  across all modules — `libg.so`'s slot is what matters in-game.
- **Render with ImGui's GLES2 backend** (`#version 100`, no VAOs). A GLES3-only
  build drew nothing on a GLES2 game context (no crash, no pixels); the ES2 path
  runs on both ES2 and ES3 contexts.

## 2. Injection: `DT_NEEDED` hijack

The overlay library `libmodmenu.so` must be loaded into the game process. On a
non-rooted device the reliable, dex-free way is to make the dynamic linker load
it as a dependency of a library that always loads — `libg.so`.

`patchelf --add-needed` **fails** on `libg.so` ("cannot find section
corresponding to DT_JMPREL": its section headers don't describe the PLT relocs,
as is common in release Android libraries). And `libg.so` has **no spare
`DT_NULL`** slot in `.dynamic` and **no padding** in `.dynstr`, so a new
`DT_NEEDED` entry can't simply be appended in place.

So `tools/inject_overlay.py` **hijacks an existing, non-essential `DT_NEEDED`**:
it overwrites the name string of `libsentry-android.so` (crash reporting) in
`.dynstr`, in place, with `libmodmenu.so\0` + NUL padding. The linker then loads
our library wherever libsentry-android used to load. This changes **zero bytes
of size** and touches nothing but that one string.

Safety checks the tool enforces before writing:

- The target must actually be a `DT_NEEDED` and its name must be ≥ `len("libmodmenu.so")`.
- The target's bytes must not be a **shared tail** of any `.dynsym` name (verified
  by walking the real symbol count via `DT_GNU_HASH`/`DT_HASH`), so overwriting
  can't corrupt another string. (`libsentry-android.so`, `libfmodstudio.so`,
  `libscid_sdk.so` are all safe; `libsentry.so` is too short.)
- `libg.so` imports **no symbols** from `libsentry-android.so`, so dropping it
  from libg's direct dependencies cannot break libg's `BIND_NOW` resolution.

To keep the hijacked library loaded anyway, **`libmodmenu.so` re-declares
`libsentry-android.so` as its own `DT_NEEDED`** (added with `patchelf`, which
*does* work on our NDK-built library). Load order becomes
`libg.so → libmodmenu.so → libsentry-android.so`, i.e. sentry still initializes
at effectively the same point.

## 3. Rendering: `eglSwapBuffers` GOT hook

`libflutter.so` imports `eglSwapBuffers` as a normal PLT symbol (confirmed in its
dynamic symbol table), so every presented frame goes through a GOT slot we can
rewrite — no inline-hook engine needed for rendering.

`src/got_hook.cpp` walks every loaded module with `dl_iterate_phdr`, parses each
one's `DT_JMPREL`/`DT_REL` relocations (ELF32 `Elf32_Rel`,
`R_ARM_JUMP_SLOT`/`R_ARM_GLOB_DAT`/`R_ARM_ABS32`), finds the slot whose symbol is
`eglSwapBuffers`, `mprotect`s the page writable and replaces the pointer with our
hook. The real address is captured (via `dlsym(RTLD_NEXT, …)`) so we can chain.

`src/overlay.cpp`:

- A `__attribute__((constructor))` starts a thread that re-runs the hooker every
  0.5 s for ~60 s, catching `libflutter`/`libg` whenever they load, and also
  hooks `eglSwapBuffersWithDamageKHR`. Logs each pass to logcat (`ORoyaleOverlay`).
- The hook `HookedSwap(dpy, surf)` lazily initializes an ImGui context +
  `ImGui_ImplOpenGL3_Init("#version 100")` on the render thread (where the GL
  context is current), sets `DisplaySize` from `eglQuerySurface`, draws a
  foreground marker + HUD, renders with the GLES2 backend, then calls the real
  `eglSwapBuffers`. It logs `GL_VERSION`/`GL_RENDERER` on the first frame.

The library links only standard system libs (`libEGL`, `libGLESv2`, `liblog`,
`libandroid`, `libc`, `libm`, `libdl`) and `-static-libstdc++`, so it carries no
`libc++_shared` version dependency.

**Unverified / known risks (M1):**

- Not run on a device. The hook *target* is confirmed correct, but the live
  Flutter GL state (sRGB framebuffer, scissor/blend left set, multiple
  contexts/surfaces) could need state fixes in the frame path.
- If a device uses `eglSwapBuffersWithDamageKHR` (resolved via
  `eglGetProcAddress`) instead of `eglSwapBuffers`, the GOT hook is bypassed;
  the fallback is to also intercept `eglGetProcAddress`. Not needed on the
  symbols seen here, but device-dependent.

## 4. Input (M2 — designed, not built)

There is no touch input yet, so M1 is display-only. Flutter delivers touches
Java-side (`FlutterView.onTouchEvent`) into the engine via a JNI pointer-data
packet. The plan:

1. Inline-hook the engine's pointer-dispatch entry (Dobby, vendored, supports
   `armeabi-v7a`) — located by hooking `RegisterNatives` or by signature.
2. Parse the Flutter `PointerData` packet (documented struct: change, kind,
   `physicalX/Y`, …) and feed ImGui's IO.
3. When the menu is open and a touch lands on an ImGui window, **swallow** it
   (don't forward to the engine) so taps don't also hit the game.

This is the genuinely hard, device-sensitive part and must be iterated on a real
device.

## 5. Build / repackage / sign pipeline

```
overlay/build.sh            # NDK: compile libmodmenu.so (armeabi-v7a, API 23+)
tools/inject_overlay.py     # hijack a DT_NEEDED in libg.so -> libmodmenu.so
tools/repackage_apk.py      # in-place zip surgery: replace libg.so, add libmodmenu.so
tools/SignApk.java          # apksig v1+v2+v3 (emits v2+v3; v3 used at minSdk 29)
tools/build_modded_apk.sh   # one command: all of the above from the prebuilt lib
```

`repackage_apk.py` copies every untouched entry's bytes verbatim (no
recompression); `apksig` realigns the uncompressed `.so` entries to 4 KiB during
signing (verified: `libg.so`/`libmodmenu.so` data offsets are 4096-aligned, and
the signing block contains valid v2 + v3). The APK is re-signed with a fresh
key, so the original must be uninstalled before installing the modded build.

## 6. On-device test plan

1. Uninstall OpenROYALE. Install `OpenROYALE.modded.apk`. Launch.
2. **M1 pass =** a translucent "OpenROYALE overlay | FPS WxH" banner at the top
   of the screen once the game is rendering. `adb logcat -s ORoyaleOverlay`
   shows `libmodmenu loaded`, `hooked eglSwapBuffers … in …/libflutter.so`, and
   `ImGui initialized (GL_VERSION=…)`.
3. If it launches but no banner: capture `logcat -s ORoyaleOverlay` — tells us
   whether the library loaded, whether the hook installed, and whether ImGui
   init ran. That pinpoints which stage to fix next.
4. If it won't start: `adb logcat` around the crash (linker `CANNOT LINK`,
   or a GL error) identifies the cause.

## 7. What an overlay can and cannot do here

OpenROYALE's mods are **server-side** (the client is the stock game). A
client-side overlay therefore **cannot** grant resources, unlock cards, or
change anything the server is authoritative over — those are not client flags to
flip, unlike the Nulls build. What a client overlay *can* realistically do:
cosmetic/UX HUD (FPS, info, timers), and anything derivable from game state we
reverse out of `libg.so`'s memory (e.g. on-screen labels/overlays) — each such
feature is its own `libg.so` reversing effort. This is worth settling before
investing in M2/M3.

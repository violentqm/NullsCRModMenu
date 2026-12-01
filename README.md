# NullsCRModMenu

Patches for the ImGui mod menu (`lib/arm64-v8a/clashserverlua.so`) in
`Nulls_v16_HackMenuVIP.ai (3).apk`. Only the menu library is changed:
`libg.so` and `classes.dex` (the game and its server communication) are not touched.

## Changes

| Change | How |
|---|---|
| Removed **Freeze enemy**, **Free cards**, **Auto play** (and its Slot Y panel), **Elixir speed** | The menu jumps straight from the Preview / Me row to the Map row (`0x4790c: b 0x4a860`). Their toggles are in `.bss`, aren't saved to the config, and only those buttons set them, so they stay off. |
| **Less lag** | The menu looked up the game library's address by walking every loaded library (`dl_iterate_phdr`, with `/proc/self/maps` as a fallback) several times per frame, with no caching. The result is now cached; it can't change while the game is running. Other per-frame work was checked: settings are read once, and file writes only happen on button presses or dumps. |
| **Cleaner deck viewer** | No glow around the panel, muted card-rarity frames, subtle borders, a soft shadow behind text instead of teal, violet accents instead of bright purple, lavender and pink. |
| **On-screen crash report** | After a crash, the next launch shows a small panel at the top-left with the menu's crash log (signal, address, thread and the menu step that was running, the "crumb"). **Hide** closes it and empties the log, so it only comes back after a new crash. Used to track down the end-of-match crash. |
| **Auto Me: root cause fixed** | Auto never worked, even in the original menu, because of Android's heap pointer tags. The elixir hook stored each player's component pointer with the tag still in the top byte, while the detection compares against untagged pointers, so they never matched. The hook now strips the tag after calling the game's original function, which still receives the tagged pointer. That lets the menu's own "bottom bar" detection work. |
| **Deck viewer / Preview theme** | The HUD panel (YOUR HAND / ENEMY HAND, NEXT) now matches the menu: dark translucent panel, violet header for your hand and indigo for the enemy's (was green and red), soft white edges instead of gold, and darker card tiles. Card rarity and elixir colours are unchanged. |
| **Auto Me: P0 / P1, v2** | The first version picked a side from one camera reading at the very start of a battle. That reading could still be the loading screen's camera, and it crashed games on entering a battle. Now Auto ignores the first 2 seconds of each battle and uses only camera readings captured during that battle, counting each reading once. It collects 60 readings and decides only if at least 90% agree; otherwise it starts over. Until it decides, Auto stays undecided, just like the original menu. Set `ENABLE_CAMERA_AUTO_ME = False` to turn it off. |
| (first version) Auto **Me: P0 / P1** | Auto mode now uses the orientation of the battle camera that the menu already captures each frame (`m0` at `0x10c238`): `m0 > 0` means P1 and `m0 < 0` means P0. The library already uses the same rule for Auto **Flip labels**. If there's no fresh camera sample (within 2 s of the current battle's elixir tick), it falls back to the old heuristic. |
| Fixed Auto mode for **Flip labels** | Auto flip is calculated from the detected player (`flip = (me == P0)`). It never worked because detection never resolved. Fixing detection fixes it. |
| Restyled the **menu toggle** | The toggle is the collapsed menu window (originally titled "Elixir"). The `Begin()` call is wrapped so that while it's collapsed it shows as a medium-sized, ~70% transparent grey-white bar with faint "Menu" text, about 22% of the screen's short side wide. Opening it works as before (tap the arrow, or double-tap the bar), and the open menu looks unchanged. Colours and width are constants at the top of `tools/patch_menu.py`. |
| **Bottom-right buttons** (current) | A separate **Menu** button is pinned to the bottom-right corner of the screen and shows or hides the menu (it starts hidden). The **P** panic button sits just to its left. Neither is attached to the menu window. Taps on them go to the menu only, not to the game underneath (the card hand in battle). With panic on, the Menu button and menu disappear and only the faint P stays in the same spot. This replaces the folded-title-bar toggle described below. |
| **Panic toggle** | A small square "P" button sits right next to the menu toggle: to its right, or to its left when there's no room. Tapping it hides every overlay the menu draws (labels, HUD, previews, landing points, debug text) by emptying ImGui's foreground draw list just before `Render()`. Tapping it again brings them back. It turns faint red while panic is on. The menu keeps tracking the battle in the background, so overlays come back instantly. |
| **Panic hides the menu too** | While panic is on, the menu window is folded, drawn fully transparent and lets touches pass through to the game, so only the faint panic button is left. Tap it again and the menu toggle and all overlays come back. Without panic, closing the menu with the toggle leaves Preview / Show / HUD overlays on screen, because they don't depend on whether the menu is open. |
| **Modern theme** | Dark translucent panel with a violet accent (#7C5CFF), softer rounding and roomier spacing, applied just before the menu's own `ScaleAllSizes` so it scales with the screen. All on/off toggle buttons are recoloured: faint white when off, violet when on, with a soft violet outline instead of gold. The palette and sizes are tables at the top of `tools/patch_menu.py`. |
| Fixed the menu **disappearing after leaving and returning** | The `eglSwapBuffers` hook remembered the first EGL surface and ignored every other one. Android creates a new surface when you return to the app, so the menu never drew again until a full restart. Now the hook switches to the new surface once the old one hasn't been shown for more than 1 s. If the GL context is also new, the old GL object IDs are cleared before ImGui's OpenGL backend shuts down. Before, it would delete those IDs inside the new context, where they can belong to the game's own textures and buffers. |

Why the old Auto detection failed: it compared per-player "bottom bar" and
"top bar" elixir-tick counters. The top-bar counter (`0x11bc30`) is reset but
never incremented anywhere in the library. The bottom-bar counter only gets a
value when one player's elixir ticks at least twice as often as the other's.
In a normal battle both players tick about equally, so the detected player
stayed at -1 ("battle: press Me: P0 / P1").

## Injector app (rooted phones)

`release/NullsMenuInjector.apk` is a small Android app (source in `injector-app/`) that injects the menu into an installed Nulls app with root:

- **Nulls Royale** (`nullsroyale.rel.free`, the normal game): installs the menu plus the mod's `libscid_sdk.so`. That file is the normal Nulls Connect library with one extra dependency that loads the menu. The original `libscid_sdk.so` is backed up and restored on Remove. The menu keeps its settings and crash log in `/data/data/nullsroyale.rel.free/hud`, which is this app's own folder.
- **Second box: type any package name.** Installs the menu plus the loader `libscid_sdk.so`, the same as for the normal game. If you type the old mod APK (`nullsroyale.ai.clashserverlua`), it installs just the menu, because that APK already loads it. The typed name is remembered, and only valid package names are accepted.
- After injecting, it closes the game (so the menu loads) and reopens it.

Why the normal game is better: the old mod APK crashes when a match ends. Android's crash log shows `libg.so` (the game itself, identical to the normal app's) aborting on a Java class lookup that fails in the repackaged APK. The menu isn't involved. In that APK the menu also couldn't save its settings or crash log, because it was hard-coded to the normal app's folder.
- Before injecting, it checks that the installed game is the same Nulls v16 build the menu was made for, by comparing the CRC of `libg.so`. If it isn't, it refuses and changes nothing. The menu only works on that exact build, and replacing another game's `libscid_sdk.so` breaks it. It also refuses if Android reports an install folder that belongs to a different package.
- Buttons: **Inject menu**, **Check status** (shows whether the injected menu is the one loaded), **Open game**, **Download latest menu** (fetches the newest menu builds from this branch), **Remove menu**.

Build: `SDK=... ASSETS=... sh injector-app/build.sh out.apk` (see the script header for the tools it needs).

## Inject on a rooted phone (no reinstall)

Android looks for an app's native libraries in its install folder (`/data/app/.../lib/arm64`) before the ones inside the APK, and the game loads the menu by name. `tools/inject_menu.sh` uses root to put the patched menu there, so menu updates are a ~1 MB download plus a game restart instead of an 800 MB reinstall. It works with any Nulls v16 install, including the original APK.

In Termux:

```sh
pkg install -y curl
curl -fLO https://raw.githubusercontent.com/violentqm/NullsCRModMenu/ccr-ed098926-7icm4g/tools/inject_menu.sh
sh inject_menu.sh          # download the latest menu and inject it (asks for root)
sh inject_menu.sh status   # with the game open: shows whether the injected menu is loaded
sh inject_menu.sh remove   # go back to the menu built into the APK
```

Reinstalling or updating the app clears the injected file; run the script again afterwards.

## Files

- `patched/lib/arm64-v8a/clashserverlua.so`: the patched menu library.
- `tools/patch_menu.py`: applies the patch to the original library. It checks the original instructions first.
- `patched/lib/arm64-v8a/libscid_sdk.so`: the mod's Nulls Connect library that loads the menu (used for the normal game).
- `injector-app/`, `release/NullsMenuInjector.apk`: the injector app.
- `tools/inject_menu.sh`: injects the patched menu into the installed app on a rooted phone.
- `tools/replace_stored_entry.py`: swaps the library inside the APK in place.
- `tools/SignApk.java`, `tools/VerifyApk.java`: v1/v2/v3 signing and verification using Google's `apksig`.

## Rebuild

```sh
pip install keystone-engine capstone
python3 tools/patch_menu.py original/clashserverlua.so clashserverlua.so
cp original.apk unsigned.apk
python3 tools/replace_stored_entry.py unsigned.apk lib/arm64-v8a/clashserverlua.so clashserverlua.so
# apksig.jar: https://dl.google.com/dl/android/maven2/com/android/tools/build/apksig/8.7.3/apksig-8.7.3.jar
javac -cp apksig.jar tools/SignApk.java tools/VerifyApk.java
keytool -genkeypair -keystore mod.p12 -storetype PKCS12 -storepass android -alias mod -keyalg RSA -keysize 2048 -validity 10000 -dname CN=Mod
java -cp apksig.jar:tools SignApk mod.p12 android mod unsigned.apk patched.apk
java -cp apksig.jar:tools VerifyApk patched.apk
```

The re-signed APK has a different signature from the original, so uninstall the original before installing it.

New code lives in parts of the library that are never run: the removed features' buttons, and ImGui's built-in Metrics/Debug windows (`0x93000`-`0x95000`), which are compiled in but never called. A few bytes of zero-filled memory just past `.bss` (`0x121f00`) hold the toggle, panic and frame flags.

Note: `lib/armeabi-v7a/clashserverlua.so` in the original APK is the same
64-bit binary, so a 32-bit process can't load it. It is left as is.

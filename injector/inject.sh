#!/usr/bin/env bash
# Device-side root runner: push the overlay + injector and inject into the
# running OpenROYALE process. Run with adb to a rooted device/emulator.
#
#   injector/inject.sh [path/to/libmodmenu.so] [path/to/inject]
#
# Defaults use the prebuilt overlay and a freshly built injector.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
PKG="OPEN.ROYALE.clashroyale"
PROC="$PKG"                     # main process name == package here
SO="${1:-$HERE/../overlay/prebuilt/libmodmenu.so}"
INJ="${2:-$HERE/build/inject}"
[ -f "$SO" ]  || { echo "overlay not found: $SO"; exit 1; }
[ -f "$INJ" ] || { echo "injector not found: $INJ (run injector/build.sh)"; exit 1; }

echo "[*] pushing files"
adb push "$SO"  /data/local/tmp/libmodmenu.so >/dev/null
adb push "$INJ" /data/local/tmp/inject        >/dev/null
adb shell chmod 0755 /data/local/tmp/inject

# The app's linker namespace only permits loading from app-owned paths, so copy
# the overlay into the app's native library dir (root), and inject from there.
echo "[*] locating app nativeLibraryDir"
LIBDIR=$(adb shell su -c "dumpsys package $PKG | grep -m1 nativeLibraryPath | cut -d= -f2" 2>/dev/null | tr -d '\r')
[ -n "$LIBDIR" ] || LIBDIR=$(adb shell su -c "dumpsys package $PKG | grep -m1 legacyNativeLibraryDir | cut -d= -f2" 2>/dev/null | tr -d '\r')
if [ -n "$LIBDIR" ]; then
  TARGET_SO="$LIBDIR/arm/libmodmenu.so"
  adb shell su -c "mkdir -p '$LIBDIR/arm' 2>/dev/null; cp /data/local/tmp/libmodmenu.so '$TARGET_SO' && chmod 0644 '$TARGET_SO' && (chcon u:object_r:apk_data_file:s0 '$TARGET_SO' 2>/dev/null; restorecon '$TARGET_SO' 2>/dev/null; true)"
  echo "[*] overlay copied to $TARGET_SO"
else
  TARGET_SO="/data/local/tmp/libmodmenu.so"
  echo "[!] could not find nativeLibraryDir; trying $TARGET_SO (may be blocked by namespace on Android 7+)"
fi

echo "[*] injecting into $PROC"
adb shell su -c "/data/local/tmp/inject '$PROC' '$TARGET_SO'"
echo "[*] overlay log:"
adb shell "logcat -d -s ORoyaleOverlay | tail -n 30"

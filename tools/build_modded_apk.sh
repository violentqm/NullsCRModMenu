#!/usr/bin/env bash
# Produce a signed, overlay-injected OpenROYALE APK from the original.
#
# This does NOT need the Android NDK: it uses the prebuilt overlay library
# (overlay/prebuilt/libmodmenu.so). Rebuild that library only if you changed the
# overlay source — see overlay/build.sh.
#
#   tools/build_modded_apk.sh <original.apk> <output.apk>
#
# Requirements: python3, java, keytool, unzip. apksig.jar and a signing keystore
# are fetched/created automatically under a work dir if not provided via env:
#   APKSIG_JAR=/path/apksig.jar   KEYSTORE=/path/mod.p12 (storepass "android", alias "mod")
#   MODMENU_SO=/path/libmodmenu.so  (override the prebuilt overlay library)
set -euo pipefail

IN="${1:?usage: build_modded_apk.sh <in.apk> <out.apk>}"
OUT="${2:?usage: build_modded_apk.sh <in.apk> <out.apk>}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT

MODMENU_SO="${MODMENU_SO:-$ROOT/overlay/prebuilt/libmodmenu.so}"
[ -f "$MODMENU_SO" ] || { echo "overlay library not found: $MODMENU_SO"; exit 1; }

echo "[1/5] extracting libg.so from original APK"
unzip -o -q "$IN" "lib/armeabi-v7a/libg.so" -d "$WORK"

echo "[2/5] hijacking a spare DT_NEEDED in libg.so -> libmodmenu.so"
python3 -I "$ROOT/tools/inject_overlay.py" \
    "$WORK/lib/armeabi-v7a/libg.so" "$WORK/libg.patched.so"

echo "[3/5] repackaging APK (replace libg.so, add libmodmenu.so)"
python3 -I "$ROOT/tools/repackage_apk.py" "$IN" "$WORK/unsigned.apk" \
    replace lib/armeabi-v7a/libg.so "$WORK/libg.patched.so" \
    add     lib/armeabi-v7a/libmodmenu.so "$MODMENU_SO"

echo "[4/5] signing (v2+v3 via apksig)"
APKSIG_JAR="${APKSIG_JAR:-$WORK/apksig.jar}"
if [ ! -f "$APKSIG_JAR" ]; then
  curl -sL "https://dl.google.com/dl/android/maven2/com/android/tools/build/apksig/8.7.3/apksig-8.7.3.jar" -o "$APKSIG_JAR"
fi
KEYSTORE="${KEYSTORE:-$WORK/mod.p12}"
if [ ! -f "$KEYSTORE" ]; then
  keytool -genkeypair -keystore "$KEYSTORE" -storetype PKCS12 -storepass android \
          -alias mod -keyalg RSA -keysize 2048 -validity 10000 -dname CN=Mod >/dev/null 2>&1
fi
javac -cp "$APKSIG_JAR" -d "$WORK" "$ROOT/tools/SignApk.java" "$ROOT/tools/VerifyApk.java"
java -cp "$APKSIG_JAR:$WORK" SignApk "$KEYSTORE" android mod "$WORK/unsigned.apk" "$OUT"

echo "[5/5] verifying"
java -cp "$APKSIG_JAR:$WORK" VerifyApk "$OUT"
echo "done -> $OUT"
echo "NOTE: this APK is signed with a new key; uninstall the original OpenROYALE first."

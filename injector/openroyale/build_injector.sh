#!/usr/bin/env bash
# Build the multi-target OpenRoyaleInjector.apk.
#
# This rewrites the Nulls injector's MainActivity in Java (src/) to add a
# runtime profile picker — OpenROYALE (arm32), Nulls, Nulls v2 (both arm64),
# and Custom (OpenROYALE menu + typed package) — while keeping the original
# root companion-shim injection mechanism. The app's manifest and resources are
# reused from the reference APK; only classes.dex and the bundled payloads are
# replaced.
#
# Payloads bundled (assets/):
#   or_menu.so      arm32 overlay            (overlay/build.sh)
#   or_shim.so      arm32 forwarding shim    (injector/scid_shim.c)
#   nulls_a_menu.so arm64 Nulls menu         (REF_APK assets/clashserverlua.so)
#   nulls_b_menu.so arm64 Nulls menu, v2     (patched/lib/arm64-v8a/clashserverlua.so)
#   nulls_shim.so   arm64 stub shim          (REF_APK assets/libscid_sdk.so)
#
# Requirements (env):
#   REF_APK=/path/NullsMenuInjector.apk   (manifest + resources + arm64 Nulls payloads)
#   ANDROID_NDK=/path/android-ndk-r27c
#   ANDROID_JAR=/path/android.jar         (any recent platform)
#   D8_JAR=/path/r8.jar                   (D8; recent r8, build-tools' d8 8.2 has a bug)
#   APKSIG_JAR=/path/apksig-8.7.3.jar
#   KEYSTORE=...  (PKCS12 storepass "android" alias "mod"; auto-created if unset)
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"; ROOT="$(cd "$HERE/../.." && pwd)"
: "${REF_APK:?}"; : "${ANDROID_NDK:?}"; : "${ANDROID_JAR:?}"; : "${D8_JAR:?}"; : "${APKSIG_JAR:?}"
W="$(mktemp -d)"; trap 'rm -rf "$W"' EXIT
CC="$ANDROID_NDK/toolchains/llvm/prebuilt/linux-x86_64/bin/armv7a-linux-androideabi23-clang"

echo "[1/6] arm32 overlay + forwarding shim"
bash "$ROOT/overlay/build.sh" "$W/or_menu.so"
"$CC" -O2 -fPIC -shared -nostdlib -Wl,-soname,libscidshim.so "$ROOT/injector/scid_shim.c" -o "$W/or_shim.so"
patchelf --add-needed libscid_sdk.so.orig "$W/or_shim.so"
patchelf --add-needed clashserverlua.so   "$W/or_shim.so"

echo "[2/6] arm64 Nulls payloads"
unzip -o -q "$REF_APK" assets/clashserverlua.so assets/libscid_sdk.so AndroidManifest.xml resources.arsc -d "$W/ref"
cp "$W/ref/assets/clashserverlua.so" "$W/nulls_a_menu.so"
cp "$W/ref/assets/libscid_sdk.so"    "$W/nulls_shim.so"
cp "$ROOT/patched/lib/arm64-v8a/clashserverlua.so" "$W/nulls_b_menu.so"

echo "[3/6] compile MainActivity.java"
mkdir -p "$W/classes"
javac -g:none -cp "$ANDROID_JAR" -source 8 -target 8 -d "$W/classes" \
    "$HERE/src/com/nullsmod/injector/MainActivity.java"

echo "[4/6] dex"
java -cp "$D8_JAR" com.android.tools.r8.D8 --min-api 26 --lib "$ANDROID_JAR" \
    --output "$W" $(find "$W/classes" -name '*.class')

echo "[5/6] package (reuse reference manifest + resources)"
python3 -I - "$REF_APK" "$W/unsigned.apk" "$W" <<'PY'
import zipfile,sys,os
src,out,W=sys.argv[1:4]
keep={'AndroidManifest.xml','resources.arsc'}
assets=['or_menu.so','or_shim.so','nulls_a_menu.so','nulls_b_menu.so','nulls_shim.so']
zin=zipfile.ZipFile(src); zout=zipfile.ZipFile(out,'w',zipfile.ZIP_DEFLATED)
for zi in zin.infolist():
    if zi.filename in keep:
        o=zipfile.ZipInfo(zi.filename,date_time=zi.date_time); o.compress_type=zi.compress_type; o.external_attr=zi.external_attr
        zout.writestr(o, zin.read(zi.filename))
zout.writestr('classes.dex', open(os.path.join(W,'classes.dex'),'rb').read())
for a in assets: zout.writestr('assets/'+a, open(os.path.join(W,a),'rb').read())
zout.close()
PY

echo "[6/6] sign"
KEYSTORE="${KEYSTORE:-$W/mod.p12}"
[ -f "$KEYSTORE" ] || keytool -genkeypair -keystore "$KEYSTORE" -storetype PKCS12 -storepass android -alias mod -keyalg RSA -keysize 2048 -validity 10000 -dname CN=Mod >/dev/null 2>&1
javac -cp "$APKSIG_JAR" -d "$W" "$ROOT/tools/SignApk.java" "$ROOT/tools/VerifyApk.java"
OUT="${OUT:-$HERE/OpenRoyaleInjector.apk}"
java -cp "$APKSIG_JAR:$W" SignApk "$KEYSTORE" android mod "$W/unsigned.apk" "$OUT"
java -cp "$APKSIG_JAR:$W" VerifyApk "$OUT"
echo "done -> $OUT"

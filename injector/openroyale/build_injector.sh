#!/usr/bin/env bash
# Build the multi-target, ABI-aware OpenRoyaleInjector.apk.
#
# MainActivity (src/) has a runtime profile picker — OpenROYALE, Nulls, Nulls v2,
# Custom — and detects the installed game's ABI (arm/arm64) at inject time,
# installing the matching menu + shim into the right lib/<abi> dir. Mechanism is
# the original root companion-shim; manifest/resources are reused from REF_APK.
#
# Payloads bundled (assets/):
#   or_menu_arm.so / or_menu_arm64.so    our overlay, both ABIs   (overlay/build.sh)
#   or_shim_arm.so / or_shim_arm64.so    forwarding shim, both    (injector/scid_shim.c)
#   nulls_a_menu.so                      arm64 Nulls menu         (REF_APK)
#   nulls_b_menu.so                      arm64 Nulls menu v2      (patched/lib/arm64-v8a/…)
#   nulls_shim.so                        arm64 Nulls stub shim    (REF_APK)
#
# Requirements (env): REF_APK, ANDROID_NDK, ANDROID_JAR, D8_JAR (recent r8.jar),
# APKSIG_JAR, optional KEYSTORE (PKCS12 storepass "android" alias "mod").
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"; ROOT="$(cd "$HERE/../.." && pwd)"
: "${REF_APK:?}"; : "${ANDROID_NDK:?}"; : "${ANDROID_JAR:?}"; : "${D8_JAR:?}"; : "${APKSIG_JAR:?}"
W="$(mktemp -d)"; trap 'rm -rf "$W"' EXIT
TC="$ANDROID_NDK/toolchains/llvm/prebuilt/linux-x86_64/bin"

echo "[1/6] overlays + shims (arm, arm64)"
ABI=armeabi-v7a bash "$ROOT/overlay/build.sh" "$W/or_menu_arm.so"
ABI=arm64-v8a   bash "$ROOT/overlay/build.sh" "$W/or_menu_arm64.so"
"$TC/armv7a-linux-androideabi23-clang" -O2 -fPIC -shared -Wl,-soname,libscidshim.so "$ROOT/injector/scid_shim.c" -ldl -llog -o "$W/or_shim_arm.so"
"$TC/aarch64-linux-android23-clang"    -O2 -fPIC -shared -Wl,-soname,libscidshim.so "$ROOT/injector/scid_shim.c" -ldl -llog -o "$W/or_shim_arm64.so"
for s in or_shim_arm or_shim_arm64; do
  patchelf --add-needed libscid_sdk.so.orig "$W/$s.so"; patchelf --add-needed clashserverlua.so "$W/$s.so"
done
# ptrace injector binaries (runtime injection, used by the OpenROYALE/Custom path)
"$TC/aarch64-linux-android23-clang"    -O2 -fPIE -pie "$ROOT/injector/inject.c" -ldl -o "$W/inject_arm64"
"$TC/armv7a-linux-androideabi23-clang" -O2 -fPIE -pie "$ROOT/injector/inject.c" -ldl -o "$W/inject_arm"

echo "[2/6] arm64 Nulls payloads"
unzip -o -q "$REF_APK" assets/clashserverlua.so assets/libscid_sdk.so -d "$W/ref"
cp "$W/ref/assets/clashserverlua.so" "$W/nulls_a_menu.so"
cp "$W/ref/assets/libscid_sdk.so"    "$W/nulls_shim.so"
cp "$ROOT/patched/lib/arm64-v8a/clashserverlua.so" "$W/nulls_b_menu.so"

echo "[3/6] compile MainActivity.java"
mkdir -p "$W/classes"
javac -g:none -cp "$ANDROID_JAR" -source 8 -target 8 -d "$W/classes" "$HERE/src/com/nullsmod/injector/MainActivity.java"

echo "[4/6] dex"
java -cp "$D8_JAR" com.android.tools.r8.D8 --min-api 26 --lib "$ANDROID_JAR" --output "$W" $(find "$W/classes" -name '*.class')

echo "[5/6] package (reuse reference manifest + resources)"
python3 -I - "$REF_APK" "$W/unsigned.apk" "$W" <<'PY'
import zipfile,sys,os
src,out,W=sys.argv[1:4]
keep={'AndroidManifest.xml','resources.arsc'}
assets=['or_menu_arm.so','or_menu_arm64.so','or_shim_arm.so','or_shim_arm64.so','nulls_a_menu.so','nulls_b_menu.so','nulls_shim.so','inject_arm','inject_arm64']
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

#!/usr/bin/env bash
# Rebuild OpenRoyaleInjector.apk by MODIFYING the existing Nulls injector app
# (com.nullsmod.injector) for OpenROYALE. This is not a new injector: it reuses
# the reference app's root companion-library-shim mechanism and changes only
# what OpenROYALE needs (ABI, payloads, expected game version, update URL).
#
# What it changes vs. the reference NullsMenuInjector.apk:
#   * assets/clashserverlua.so  -> our armeabi-v7a overlay (overlay/build.sh)
#   * assets/libscid_sdk.so      -> an armeabi-v7a *forwarding* shim: unlike the
#       Nulls build (which stubs the SDK), OpenROYALE's libscid_sdk.so is the
#       genuine 1.5 MB Supercell SCID SDK, so the shim must forward to the real
#       library (kept as .orig) and also pull in the overlay. It therefore has a
#       distinct soname (libscidshim.so) and DT_NEEDED {libscid_sdk.so.orig,
#       clashserverlua.so}. (scid_shim.c)
#   * classes.dex strings: /arm64 -> /arm, /lib/arm64 -> /lib/arm,
#       lib/arm64-v8a/libg.so -> lib/armeabi-v7a/libg.so, expected libg CRC
#       0x83a8e87b -> 0x3ed08af6 (OpenROYALE stock), update URL -> arm32 path,
#       and "Nulls v16" UI text -> "OpenROYALE".
# The target package is typed by the user in the app (default hint updated to
# OPEN.ROYALE.clashroyale); the app already branches to the shim path for any
# non-Nulls package.
#
# Requirements (env):
#   REF_APK=/path/to/NullsMenuInjector.apk   the reference injector to modify
#   ANDROID_NDK=/path/to/android-ndk-r27c
#   BAKSMALI_JAR=... SMALI_JAR=...            (google/smali fat jars, api>=26)
#   APKSIG_JAR=...                            (apksig-8.7.3.jar)
#   KEYSTORE=... (PKCS12, storepass "android", alias "mod"; auto-created if unset)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
: "${REF_APK:?set REF_APK to the reference NullsMenuInjector.apk}"
: "${ANDROID_NDK:?set ANDROID_NDK}"
: "${BAKSMALI_JAR:?set BAKSMALI_JAR}"; : "${SMALI_JAR:?set SMALI_JAR}"; : "${APKSIG_JAR:?set APKSIG_JAR}"
W="$(mktemp -d)"; trap 'rm -rf "$W"' EXIT
BRANCH="${BRANCH:-ccr-6adc1d12-w7kl0a}"
URL="https://raw.githubusercontent.com/violentqm/NullsCRModMenu/${BRANCH}/overlay/prebuilt/openroyale/"
CRC="0x3ed08af6L"
CC="$ANDROID_NDK/toolchains/llvm/prebuilt/linux-x86_64/bin/armv7a-linux-androideabi23-clang"

echo "[1/6] build arm32 overlay (clashserverlua.so)"
bash "$ROOT/overlay/build.sh" "$W/clashserverlua.so"

echo "[2/6] build arm32 forwarding shim (libscid_sdk.so)"
"$CC" -O2 -fPIC -shared -nostdlib -Wl,-soname,libscidshim.so "$ROOT/injector/scid_shim.c" -o "$W/libscid_sdk.so"
patchelf --add-needed libscid_sdk.so.orig "$W/libscid_sdk.so"
patchelf --add-needed clashserverlua.so   "$W/libscid_sdk.so"

echo "[3/6] baksmali the reference dex"
unzip -o -q "$REF_APK" classes.dex -d "$W/apk"
java -jar "$BAKSMALI_JAR" disassemble "$W/apk/classes.dex" -o "$W/smali"

echo "[4/6] apply OpenROYALE edits to smali"
find "$W/smali" -name '*.smali' -print0 | xargs -0 sed -i \
  -e 's#"/lib/arm64"#"/lib/arm"#g' \
  -e 's#"/arm64"#"/arm"#g' \
  -e 's#"lib/arm64-v8a/libg.so"#"lib/armeabi-v7a/libg.so"#g' \
  -e "s#0x83a8e87bL#${CRC}#g" \
  -e "s#https://raw.githubusercontent.com/violentqm/NullsCRModMenu/ccr-ed098926-7icm4g/patched/lib/arm64-v8a/#${URL}#g" \
  -e 's#"Game version matches Nulls v16."#"Game version matches OpenROYALE."#' \
  -e 's#"This menu was made for Nulls v16. The installed game "#"This menu was made for OpenROYALE. The installed game "#' \
  -e 's#"Nulls Menu Injector"#"OpenROYALE Menu Injector"#' \
  -e 's#"Injects the mod menu into an installed Nulls app (root)."#"Injects the overlay into an installed OpenROYALE app (root)."#' \
  -e 's#"Nulls injector log"#"OpenROYALE injector log"#' \
  -e 's#"Nulls Royale\\nnullsroyale.rel.free"#"OpenROYALE\\nOPEN.ROYALE.clashroyale"#'

echo "[5/6] reassemble dex + repackage APK"
java -jar "$SMALI_JAR" assemble --api 26 "$W/smali" -o "$W/classes.dex"
python3 -I - "$REF_APK" "$W/unsigned.apk" "$W/clashserverlua.so" "$W/libscid_sdk.so" "$W/classes.dex" <<'PY'
import zipfile,sys
src,out,overlay,shim,dex=sys.argv[1:6]
repl={'assets/clashserverlua.so':overlay,'assets/libscid_sdk.so':shim,'classes.dex':dex}
zin=zipfile.ZipFile(src); zout=zipfile.ZipFile(out,'w')
for zi in zin.infolist():
    n=zi.filename
    if n.startswith('META-INF/') and n.rsplit('.',1)[-1] in ('SF','RSA','DSA','EC','MF'): continue
    data=open(repl[n],'rb').read() if n in repl else zin.read(n)
    o=zipfile.ZipInfo(n,date_time=zi.date_time); o.compress_type=zi.compress_type; o.external_attr=zi.external_attr
    zout.writestr(o,data)
zout.close()
PY

echo "[6/6] sign"
KEYSTORE="${KEYSTORE:-$W/mod.p12}"
[ -f "$KEYSTORE" ] || keytool -genkeypair -keystore "$KEYSTORE" -storetype PKCS12 -storepass android -alias mod -keyalg RSA -keysize 2048 -validity 10000 -dname CN=Mod >/dev/null 2>&1
javac -cp "$APKSIG_JAR" -d "$W" "$ROOT/tools/SignApk.java" "$ROOT/tools/VerifyApk.java"
OUT="${OUT:-$ROOT/injector/openroyale/OpenRoyaleInjector.apk}"
java -cp "$APKSIG_JAR:$W" SignApk "$KEYSTORE" android mod "$W/unsigned.apk" "$OUT"
java -cp "$APKSIG_JAR:$W" VerifyApk "$OUT"
cp "$W/clashserverlua.so" "$ROOT/overlay/prebuilt/openroyale/clashserverlua.so"
cp "$W/libscid_sdk.so"    "$ROOT/injector/openroyale/libscid_sdk.so"
echo "done -> $OUT"

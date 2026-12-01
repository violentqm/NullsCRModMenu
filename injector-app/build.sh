#!/bin/sh
# Build the Nulls Menu Injector APK without Android Studio.
#
# Needs: java/javac, python3, and in $SDK:
#   aapt2        (from com.android.tools.build:aapt2 on Google Maven)
#   r8.jar       (com.android.tools:r8, provides D8)
#   android.jar  (android-34 platform)
#   apksig.jar + SignApk.class (see ../tools/SignApk.java), mod.p12 keystore
# and the libraries to bundle in $ASSETS:
#   clashserverlua.so                      menu for nullsroyale.rel.free
#   clashserverlua_nulls.rel.free.so       menu for nulls.rel.free
#   libscid_sdk.so                         the mod's arm64 libscid_sdk.so
#
# Usage: SDK=/path/to/sdk ASSETS=/path/to/assets sh build.sh out.apk
set -e
HERE=$(cd "$(dirname "$0")" && pwd)
OUT=${1:-NullsMenuInjector.apk}
WORK=$(mktemp -d)

"$SDK/aapt2" link --manifest "$HERE/AndroidManifest.xml" -I "$SDK/android.jar" \
    --min-sdk-version 26 --target-sdk-version 34 -o "$WORK/res.apk"

mkdir -p "$WORK/classes" "$WORK/dex"
javac --release 8 -nowarn -cp "$SDK/android.jar" \
    -d "$WORK/classes" $(find "$HERE/src" -name '*.java')
java -cp "$SDK/r8.jar" com.android.tools.r8.D8 --release --min-api 26 \
    --lib "$SDK/android.jar" --output "$WORK/dex" $(find "$WORK/classes" -name '*.class')

python3 -I - "$WORK/res.apk" "$WORK/dex/classes.dex" "$ASSETS" "$WORK/unsigned.apk" <<'EOF'
import os, sys, zipfile
res, dex, assets, out = sys.argv[1:]
with zipfile.ZipFile(res) as zin, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
    for i in zin.infolist():
        z.writestr(i, zin.read(i.filename))
    z.write(dex, "classes.dex")
    for name in ("clashserverlua.so", "clashserverlua_nulls.rel.free.so", "libscid_sdk.so"):
        z.write(os.path.join(assets, name), "assets/" + name)
EOF

java -cp "$SDK/apksig.jar:$SDK" SignApk "$SDK/mod.p12" android mod "$WORK/unsigned.apk" "$OUT"
rm -rf "$WORK"
echo "built $OUT"

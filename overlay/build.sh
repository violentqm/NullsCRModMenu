#!/usr/bin/env bash
# Build libmodmenu.so (the injected ImGui overlay).
#
# Usage: ANDROID_NDK=/path/ndk ABI=armeabi-v7a|arm64-v8a overlay/build.sh [out.so]
# Default ABI armeabi-v7a; default output overlay/build/libmodmenu-<abi>.so
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
ABI="${ABI:-armeabi-v7a}"
OUT="${1:-$HERE/build/libmodmenu-$ABI.so}"
API="${API:-23}"
NDK="${ANDROID_NDK:-${ANDROID_NDK_HOME:-}}"
[ -n "$NDK" ] || { echo "set ANDROID_NDK"; exit 1; }

TCBIN="$NDK/toolchains/llvm/prebuilt/linux-x86_64/bin"
case "$ABI" in
  armeabi-v7a) CXX="$TCBIN/armv7a-linux-androideabi${API}-clang++"; GLES="-lGLESv2" ;;
  arm64-v8a)   CXX="$TCBIN/aarch64-linux-android${API}-clang++";    GLES="-lGLESv2" ;;
  *) echo "unknown ABI $ABI"; exit 1 ;;
esac
STRIP="$TCBIN/llvm-strip"
[ -x "$CXX" ] || { echo "compiler not found: $CXX"; exit 1; }

IM="$HERE/third_party/imgui"
mkdir -p "$(dirname "$OUT")"
SRC=(
  "$HERE/src/overlay.cpp" "$HERE/src/got_hook.cpp"
  "$IM/imgui.cpp" "$IM/imgui_draw.cpp" "$IM/imgui_tables.cpp" "$IM/imgui_widgets.cpp"
  "$IM/backends/imgui_impl_opengl3.cpp"
)

"$CXX" \
  -std=c++17 -O2 -fPIC -fno-exceptions -fno-rtti -DNDEBUG \
  -DIMGUI_IMPL_OPENGL_ES2 \
  -ffunction-sections -fdata-sections -fvisibility=hidden \
  -I"$IM" -I"$IM/backends" \
  "${SRC[@]}" \
  -shared -Wl,-soname,libmodmenu.so -Wl,--gc-sections -Wl,--no-undefined \
  -static-libstdc++ \
  -lEGL $GLES -llog -landroid \
  -o "$OUT"

"$STRIP" "$OUT" || true
echo "built $OUT ($ABI)"
ls -la "$OUT"

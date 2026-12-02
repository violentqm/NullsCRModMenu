#!/usr/bin/env bash
# Build libmodmenu.so (the injected ImGui overlay) for armeabi-v7a.
#
# Usage: ANDROID_NDK=/path/to/android-ndk-r27c overlay/build.sh [out.so]
# Default output: overlay/build/libmodmenu.so
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
OUT="${1:-$HERE/build/libmodmenu.so}"
API="${API:-23}"                       # keep low for broad device coverage
NDK="${ANDROID_NDK:-${ANDROID_NDK_HOME:-}}"
[ -n "$NDK" ] || { echo "set ANDROID_NDK to your NDK root"; exit 1; }

CXX="$NDK/toolchains/llvm/prebuilt/linux-x86_64/bin/armv7a-linux-androideabi${API}-clang++"
STRIP="$NDK/toolchains/llvm/prebuilt/linux-x86_64/bin/llvm-strip"
[ -x "$CXX" ] || { echo "compiler not found: $CXX"; exit 1; }

IM="$HERE/third_party/imgui"
mkdir -p "$(dirname "$OUT")"

SRC=(
  "$HERE/src/overlay.cpp"
  "$HERE/src/got_hook.cpp"
  "$IM/imgui.cpp"
  "$IM/imgui_draw.cpp"
  "$IM/imgui_tables.cpp"
  "$IM/imgui_widgets.cpp"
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
  -lEGL -lGLESv2 -llog -landroid \
  -o "$OUT"

"$STRIP" "$OUT" || true
echo "built $OUT"
ls -la "$OUT"

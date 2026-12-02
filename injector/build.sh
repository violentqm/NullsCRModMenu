#!/usr/bin/env bash
# Build the ptrace injector executable for armeabi-v7a.
# Usage: ANDROID_NDK=/path/to/android-ndk-r27c injector/build.sh [out]
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
OUT="${1:-$HERE/build/inject}"
API="${API:-23}"
NDK="${ANDROID_NDK:-${ANDROID_NDK_HOME:-}}"
[ -n "$NDK" ] || { echo "set ANDROID_NDK"; exit 1; }
CC="$NDK/toolchains/llvm/prebuilt/linux-x86_64/bin/armv7a-linux-androideabi${API}-clang"
[ -x "$CC" ] || { echo "compiler not found: $CC"; exit 1; }
mkdir -p "$(dirname "$OUT")"
"$CC" -O2 -fPIE -pie -Wall -Wextra "$HERE/inject.c" -ldl -o "$OUT"
"$NDK/toolchains/llvm/prebuilt/linux-x86_64/bin/llvm-strip" "$OUT" || true
echo "built $OUT"; ls -la "$OUT"

#!/system/bin/sh
# Runtime overlay injection (no libscid_sdk.so modification).
# Launch the game FIRST, then: su -c 'sh <thisdir>/rtinject.sh <package>'
PKG="$1"
[ -z "$PKG" ] && { echo "usage: sh rtinject.sh <package>"; exit 1; }
DIR=$(cd "$(dirname "$0")" && pwd)
PID=$(pidof "$PKG" 2>/dev/null)
[ -z "$PID" ] && { echo "[!] $PKG is not running -- launch the game first, then re-run"; exit 1; }
BASE=$(pm path "$PKG" | sed -n 's/^package:\(.*\/base.apk\)$/\1/p' | head -1)
APKDIR=$(dirname "$BASE")
if [ -e "$APKDIR/lib/arm64/libg.so" ]; then ABI=arm64; INJ=inject_arm64; else ABI=arm; INJ=inject_arm; fi
LIBDIR="$APKDIR/lib/$ABI"
echo "[*] pid=$PID abi=$ABI"
echo "[*] libdir=$LIBDIR"
# place the overlay in the app's own lib dir (a permitted, non-writable load
# path) WITHOUT touching libscid_sdk.so, so the startup integrity check is not
# affected. Then ptrace-load it into the already-running process.
cp "$DIR/clashserverlua.so" "$LIBDIR/clashserverlua.so" || { echo "[!] copy failed"; exit 1; }
chown system:system "$LIBDIR/clashserverlua.so" 2>/dev/null
chmod 0644 "$LIBDIR/clashserverlua.so"
chcon u:object_r:apk_data_file:s0 "$LIBDIR/clashserverlua.so" 2>/dev/null
restorecon "$LIBDIR/clashserverlua.so" 2>/dev/null
cp "$DIR/$INJ" /data/local/tmp/.oinj && chmod 0755 /data/local/tmp/.oinj
# allow ptrace (EPERM as root = yama ptrace_scope and/or SELinux); restore after
echo 0 > /proc/sys/kernel/yama/ptrace_scope 2>/dev/null || true
ENF=$(getenforce 2>/dev/null); setenforce 0 2>/dev/null || true
echo "[*] SELinux was: $ENF ; injecting into pid $PID ..."
/data/local/tmp/.oinj -p "$PID" "$LIBDIR/clashserverlua.so" "libg.so"
[ "$ENF" = Enforcing ] && setenforce 1 2>/dev/null; true
echo "--- overlay log (if it loaded) ---"
cat "/data/data/$PKG/oroyale_overlay.log" 2>/dev/null | tail -40
echo "--- (to undo: rm '$LIBDIR/clashserverlua.so') ---"

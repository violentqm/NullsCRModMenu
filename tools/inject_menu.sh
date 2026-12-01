#!/data/data/com.termux/files/usr/bin/sh
# Inject the mod menu into the installed Nulls Royale app (nullsroyale.rel.free)
# on a rooted phone.
#
# The app looks for native libraries in its install folder
# (/data/app/.../lib/arm64) before the ones inside the APK, and the game loads
# the menu by name (clashserverlua.so). Putting the patched library there
# replaces the menu without reinstalling the 800 MB APK. Restart the game to
# load it.
#
# Run in Termux (not as root; it asks for root itself):
#   sh inject_menu.sh            download the latest menu from GitHub and inject it
#   sh inject_menu.sh FILE.so    inject a local file instead
#   sh inject_menu.sh remove     go back to the menu built into the APK
#   sh inject_menu.sh status     show which menu the running game has loaded
set -e

PKG=nullsroyale.rel.free
BASE=https://raw.githubusercontent.com/violentqm/NullsCRModMenu/ccr-ed098926-7icm4g/patched/lib/arm64-v8a
URL=$BASE/clashserverlua.so
NAME=clashserverlua.so
# The normal Nulls Royale app's own libscid_sdk.so doesn't load the menu; the
# mod's version is the same Nulls Connect library plus that one dependency.
SCID=libscid_sdk.so

APK=$(su -c "pm path $PKG" | head -n 1 | sed 's/^package://')
if [ -z "$APK" ]; then
    echo "Nulls ($PKG) is not installed."
    exit 1
fi
LIBDIR="$(dirname "$APK")/lib/arm64"

case "$1" in
    status)
        PID=$(su -c "pidof $PKG" || true)
        if [ -z "$PID" ]; then
            echo "The game isn't running. Start it, then run: sh inject_menu.sh status"
            exit 0
        fi
        LOADED=$(su -c "grep -m 1 $NAME /proc/$PID/maps" || true)
        case "$LOADED" in
            *"$LIBDIR"*) echo "Injected menu is loaded: $LIBDIR/$NAME" ;;
            *base.apk*)  echo "The menu built into the APK is loaded (not injected)." ;;
            "")          echo "No menu loaded yet (wait until the game is fully open)." ;;
            *)           echo "Menu loaded from: $LOADED" ;;
        esac
        exit 0
        ;;
    remove)
        su -c "rm -f '$LIBDIR/$NAME'; if [ -f '$LIBDIR/$SCID.orig' ]; then mv -f '$LIBDIR/$SCID.orig' '$LIBDIR/$SCID'; else rm -f '$LIBDIR/$SCID'; fi; am force-stop $PKG"
        echo "Removed. The game will use the menu built into the APK next time it starts."
        exit 0
        ;;
esac

TMP="${TMPDIR:-$HOME}/$NAME"
TMPSCID="${TMPDIR:-$HOME}/$SCID"
if [ -n "$1" ]; then
    cp "$1" "$TMP"
else
    echo "Downloading the latest menu..."
    curl -fL --retry 3 -o "$TMP" "$URL"
fi
curl -fL --retry 3 -o "$TMPSCID" "$BASE/$SCID"

# sanity check: a 64-bit ARM ELF library
MAGIC=$(od -An -tx1 -N5 "$TMP" | tr -d ' \n')
if [ "$MAGIC" != "7f454c4602" ]; then
    echo "That file isn't a 64-bit Android library; not injecting."
    exit 1
fi

su -c "
    set -e
    mkdir -p '$LIBDIR'
    cp '$TMP' '$LIBDIR/$NAME'
    if [ -f '$LIBDIR/$SCID' ] && [ ! -f '$LIBDIR/$SCID.orig' ]; then cp '$LIBDIR/$SCID' '$LIBDIR/$SCID.orig'; fi
    cp '$TMPSCID' '$LIBDIR/$SCID'
    chmod 644 '$LIBDIR/$SCID'
    chown -R system:system '$(dirname "$LIBDIR")'
    chmod 755 '$(dirname "$LIBDIR")' '$LIBDIR'
    chmod 644 '$LIBDIR/$NAME'
    chcon -R u:object_r:apk_data_file:s0 '$(dirname "$LIBDIR")'
    am force-stop $PKG
"
echo "Injected into $LIBDIR"
echo "Open the game, then run: sh inject_menu.sh status"

#!/bin/sh
# klipper-sections.sh install|remove
# The Klipper sections that come with the Mode Monitor, copied to klipper/config/mode-monitor/: one <plugin>.cfg for each plugin that
# they are for. Only files with the first line below are ever written over or removed.
MARK="# Written by the Mode Monitor"
FROM="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)/config/mode-monitor"
CONFIG="${OC_KLIPPER_CONFIG:-$HOME/printer_data/config}"
TO="$CONFIG/mode-monitor"
ours() { [ -f "$1" ] && [ ! -L "$1" ] && head -n 1 "$1" | grep -q "^$MARK"; }

case "${1:-}" in
install)
    [ -d "$CONFIG" ] || exit 0
    [ -d "$TO" ] || { mkdir "$TO" && chmod 755 "$TO"; } || exit 1
    for f in "$FROM"/*.cfg; do
        n="$(basename "$f")"
        if cmp -s "$f" "$TO/$n"; then continue; fi
        if [ -e "$TO/$n" ] && ! ours "$TO/$n"; then echo "[Mode Monitor] $TO/$n is yours: left as it is."; continue; fi
        if cp "$f" "$TO/.$n.new" && chmod 644 "$TO/.$n.new" && mv -f "$TO/.$n.new" "$TO/$n"; then
            echo "[Mode Monitor] Klipper sections: mode-monitor/$n"
        else
            rm -f "$TO/.$n.new"; echo "[Mode Monitor] WARNING: $TO/$n not written."
        fi
    done
    # one of a version before that is no longer there
    for f in "$TO"/*.cfg; do
        if ours "$f" && [ ! -f "$FROM/$(basename "$f")" ]; then rm -f "$f"; fi
    done
    ;;
remove)
    for f in "$TO"/*.cfg; do
        if ours "$f"; then rm -f "$f"; fi
    done
    rmdir "$TO" 2>/dev/null || true
    ;;
*) echo "usage: $0 install|remove"; exit 2 ;;
esac
exit 0

#!/bin/sh
if [ -d /usr/data/opencreator ]; then
    echo "ERROR: this is the printer, and this plugin is for the SBC."
    echo "On the printer: oc-plugin install https://github.com/pappicio/api-server"
    exit 1
fi
set -eu

OC_ID="oc-tunneled-mode-monitor"
APP_NAME="klipper-mode-monitor"
SERVICE_NAME="${APP_NAME}.service"
APP_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
PLUGIN_DIR=$APP_DIR
# shellcheck source=scripts/lib.sh
. "$APP_DIR/scripts/lib.sh"

OWNER_GROUP=$(id -gn "$OWNER")
CONFIG_FILE="$CONFIG_DIR/config.json"
SERVICE_DEST="$SYSTEMD_DIR/$SERVICE_NAME"
SUDOERS_DIR=${OC_SUDOERS_DIR:-/etc/sudoers.d}
SUDOERS_FILE="$SUDOERS_DIR/${APP_NAME}-${OWNER}"
USER_MARKER="$APP_DIR/.installed-user"

log() { printf '\n[%s] %s\n' "$APP_NAME" "$1"; }
fail() { echo "ERROR: $*" >&2; exit 1; }

[ -x /usr/bin/python3 ] || fail "Python 3 is required."
if [ -n "$SUDO" ]; then command -v sudo >/dev/null 2>&1 || fail "sudo is required."; fi

for file in \
    klipper_mode_monitor.py \
    backend/dashboard_server.py \
    backend/plugins.py \
    backend/bridge.py \
    bin/oc-bridge \
    frontend/index.html \
    frontend/dashboard.js \
    frontend/dashboard.css \
    integration/opencreator-inject.js
do
    [ -f "$APP_DIR/$file" ] || fail "Missing project file: $file"
done

log "Checking configuration..."
if [ ! -f "$CONFIG_FILE" ]; then
    run_as_owner mkdir -p "$CONFIG_DIR"
    printf '{\n    "creator_ip": "%s"\n}\n' "${OC_CREATOR_IP:-opencreatorsoc.local}" | run_as_owner tee "$CONFIG_FILE" >/dev/null
    echo "Created $CONFIG_FILE (creator_ip = ${OC_CREATOR_IP:-opencreatorsoc.local})."
fi
/usr/bin/python3 - "$CONFIG_FILE" <<'PY'
import json
import re
import sys
with open(sys.argv[1], encoding="utf-8") as f:
    config = json.load(f)
if not re.fullmatch(r"[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*", str(config["creator_ip"])):
    raise SystemExit("Invalid creator_ip in config.json")
print("Configuration valid. Existing settings preserved.")
PY

log "Linking the Mainsail/Fluidd integration script..."
UI_DIR="$OWNER_HOME/opencreator-ui"
UI_LINK="$UI_DIR/opencreator-inject.js"
UI_SRC="$APP_DIR/integration/opencreator-inject.js"
run_as_owner mkdir -p "$UI_DIR"
if [ -e "$UI_LINK" ] && [ ! -L "$UI_LINK" ]; then
    run_as_owner mv "$UI_LINK" "$UI_LINK.bak-$(date +%Y%m%d-%H%M%S)"
fi
run_as_owner ln -sfn "$UI_SRC" "$UI_LINK"
echo "OK: $UI_LINK -> $UI_SRC"
if ! grep -rqs "opencreator-inject.js" /etc/nginx/sites-enabled/; then
    echo "WARNING: nginx does not load the integration script, so there is no OpenCreator button in Mainsail/Fluidd."
    echo "Add to the Mainsail/Fluidd server block (/etc/nginx/sites-available/<site>):"
    echo "    inside 'location / { ... }':"
    echo "        sub_filter '</body>' '<script src=\"/opencreator-inject.js\"></script></body>';"
    echo "        sub_filter_once on;"
    echo "    and a new block:"
    echo "        location = /opencreator-inject.js { alias $UI_LINK; }"
    echo "then: sudo nginx -t && sudo systemctl reload nginx"
fi

log "Preparing the bridge folders and the oc-bridge command..."
BRIDGE_DIR="$OWNER_HOME/printer_data/bridge"
run_as_owner mkdir -p "$BRIDGE_DIR/data" "$BRIDGE_DIR/cmd"
run_as_owner chmod 0755 "$BRIDGE_DIR" "$BRIDGE_DIR/data" "$BRIDGE_DIR/cmd"
chmod 0755 "$APP_DIR/bin/oc-bridge" 2>/dev/null || true
run_as_owner mkdir -p "$OWNER_HOME/.local/bin"
run_as_owner ln -sfn "$APP_DIR/bin/oc-bridge" "$OWNER_HOME/.local/bin/oc-bridge"
# anche in /usr/local/bin: i servizi e gli script dei plugin non hanno ~/.local/bin nel PATH
SYS_BIN=${OC_SYS_BIN:-/usr/local/bin}
if $SUDO ln -sfn "$APP_DIR/bin/oc-bridge" "$SYS_BIN/oc-bridge" 2>/dev/null; then
    echo "OK: $SYS_BIN/oc-bridge"
else
    echo "WARNING: unable to link $SYS_BIN/oc-bridge (use $OWNER_HOME/.local/bin/oc-bridge)"
fi
echo "OK: $BRIDGE_DIR/{data,cmd}, $OWNER_HOME/.local/bin/oc-bridge"

log "Klipper sections of the other plugins (config/mode-monitor)..."
rm -f "$APP_DIR/config/oc_soc_notifier.cfg"     # its name until 2.12.1
run_as_owner env OC_KLIPPER_CONFIG="$CONFIG_DIR" sh "$APP_DIR/scripts/klipper-sections.sh" install || echo "WARNING: Klipper sections not written."
# What is now there leaves my-printer.cfg, after a backup
[ ! -f "$CONFIG_DIR/mode-monitor/mode-monitor.cfg" ] ||
    run_as_owner python3 "$APP_DIR/scripts/clean_my_printer.py" "$CONFIG_DIR/my-printer.cfg" || echo "WARNING: my-printer.cfg not cleaned."

log "Checking Python syntax..."
/usr/bin/python3 - "$APP_DIR/klipper_mode_monitor.py" "$APP_DIR/backend/dashboard_server.py" "$APP_DIR/backend/plugins.py" "$APP_DIR/backend/bridge.py" "$APP_DIR/bin/oc-bridge" <<'PY'
import ast
import sys
for path in sys.argv[1:]:
    with open(path, encoding="utf-8") as f:
        ast.parse(f.read(), path)
PY

log "Checking restart permissions..."
RULES='/usr/bin/systemctl restart klipper.service
/usr/bin/systemctl restart --no-block KlipperScreen.service'
if [ -n "$SUDO" ]; then
    SUDO_LIST=$(sudo -n -l 2>/dev/null || true)
else
    SUDO_LIST=$(sudo -n -l -U "$OWNER" 2>/dev/null || true)
fi
MISSING=0
case "$SUDO_LIST" in
    *'NOPASSWD: ALL'*) ;;
    *)
        printf '%s\n' "$RULES" | while IFS= read -r rule; do
            [ -n "$rule" ] || continue
            if ! printf '%s\n' "$SUDO_LIST" | grep -F "$rule" >/dev/null 2>&1; then
                echo "$rule" >> "${TMPDIR:-/tmp}/oc-tmm-missing-$$"
            fi
        done
        if [ -s "${TMPDIR:-/tmp}/oc-tmm-missing-$$" ]; then MISSING=1; fi
        rm -f "${TMPDIR:-/tmp}/oc-tmm-missing-$$"
        ;;
esac

if [ "$MISSING" -eq 1 ]; then
    SUDOERS_TMP=$(mktemp)
    printf '%s ALL=(root) NOPASSWD: /usr/bin/systemctl restart klipper.service\n' "$OWNER" > "$SUDOERS_TMP"
    printf '%s ALL=(root) NOPASSWD: /usr/bin/systemctl restart --no-block KlipperScreen.service\n' "$OWNER" >> "$SUDOERS_TMP"
    if ! $SUDO visudo -cf "$SUDOERS_TMP"; then
        rm -f "$SUDOERS_TMP"
        fail "Invalid sudoers rule."
    fi
    $SUDO install -o root -g root -m 0440 "$SUDOERS_TMP" "$SUDOERS_FILE"
    rm -f "$SUDOERS_TMP"
    log "Restart permissions installed."
else
    log "Existing passwordless permissions are sufficient."
fi

log "Removing the legacy Mode Monitor (systemd service and ~/klipper_mode_monitor) if present..."
# the copy that older api-server versions installed outside the plugins folder
$SUDO systemctl disable --now "$SERVICE_NAME" >/dev/null 2>&1 || true
$SUDO rm -f "$SERVICE_DEST"
LEGACY_DIR="$OWNER_HOME/klipper_mode_monitor"
if [ -d "$LEGACY_DIR" ] && [ "$(cd "$LEGACY_DIR" && pwd -P)" != "$APP_DIR" ]; then
    $SUDO rm -rf "$LEGACY_DIR"
    log "Removed $LEGACY_DIR"
fi
# The folder of an old Mode Monitor: nothing reads it any more, the file in use is config/config.json.
OLD="$CONFIG_DIR/klipper_mode_monitor"
if [ -d "$OLD" ] && [ ! -L "$OLD" ]; then
    if [ -z "$(ls -A "$OLD" | grep -vxE 'config\.json(\.tmp)?' || true)" ]; then
        rm -f "$OLD/config.json" "$OLD/config.json.tmp" && rmdir "$OLD" && echo "Removed $OLD (no longer used)" || true
    else
        echo "NOTE: $OLD is no longer used, but it holds other files: left there, delete it if you don't need them"
    fi
fi
printf '%s\n' "$OWNER" | run_as_owner tee "$USER_MARKER" >/dev/null
$SUDO systemctl daemon-reload

log "Checking the oc-tunneled-mdns plugin (mDNS names opencreatorsbc.local / opencreatorsoc.local)..."
# OC_MDNS_NO_PEER=1: the Creator side is not set up from here (the api-server does it there). Never fatal.
MDNS_URL="https://github.com/pappicio/oc-tunneled-mdns.git"
if [ -d "$(dirname "$APP_DIR")/oc-tunneled-mdns" ] || [ -d "$OWNER_HOME/printer_data/plugins/oc-tunneled-mdns" ]; then
    echo "oc-tunneled-mdns already installed."
elif command -v oc-plugin >/dev/null 2>&1 || [ -x /usr/local/bin/oc-plugin ]; then
    OCP=$(command -v oc-plugin 2>/dev/null || echo /usr/local/bin/oc-plugin)
    run_as_owner env OC_MDNS_NO_PEER=1 "$OCP" install "$MDNS_URL" ||
        echo "WARNING: oc-tunneled-mdns not installed. The Mode Monitor works without it."
else
    echo "WARNING: oc-plugin not found, oc-tunneled-mdns not installed."
fi

if [ "$(id -u)" -ne 0 ]; then
# Other side (SoC / SBC), mDNS, API Server and Mode Monitor: asks, and installs only what is missing. Never fatal.
OC_PEER_OUT="$(mktemp)"; OC_PEER_KEEP=1; export OC_PEER_OUT OC_PEER_KEEP      # its answers, for the link below
sh "$APP_DIR/scripts/oc-peer.sh" sbc "${1:-}" || true
# OpenCreator's link between the SBC and the printer (oc-plugin link): asks once, tunneled mode only. Never fatal.
sh "$APP_DIR/scripts/oc-link.sh" || true
rm -f "$OC_PEER_OUT"
fi

log "Installation files prepared. oc-plugin will manage service start/stop."
echo "Project: $APP_DIR"
echo "User: $OWNER"
echo "Lifecycle: oc-plugin"
echo "Port: 8765"
echo "Configuration preserved: $CONFIG_FILE"

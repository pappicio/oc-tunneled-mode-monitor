#!/bin/sh
set -eu

OC_ID="oc-tunneled-mode-monitor"
APP_NAME="klipper-mode-monitor"
SERVICE_NAME="${APP_NAME}.service"
APP_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
PLUGIN_DIR=$APP_DIR
# shellcheck source=scripts/lib.sh
. "$APP_DIR/scripts/lib.sh"

USER_MARKER="$APP_DIR/.installed-user"

if [ -f "$USER_MARKER" ]; then
    INSTALLED_USER=$(cat "$USER_MARKER")
    if [ -n "$INSTALLED_USER" ] && [ "$INSTALLED_USER" != "$OWNER" ]; then
        echo "Installation user mismatch ($INSTALLED_USER installed it). No changes made." >&2
        exit 1
    fi
fi

# oc-plugin is responsible for stopping/disabling the service before uninstall.
echo "Removing service unit..."
$SUDO rm -f "$SYSTEMD_DIR/$SERVICE_NAME"
$SUDO systemctl daemon-reload
rm -f "$USER_MARKER"
UI_LINK="$OWNER_HOME/opencreator-ui/opencreator-inject.js"
if [ -L "$UI_LINK" ] && [ "$(readlink "$UI_LINK")" = "$APP_DIR/integration/opencreator-inject.js" ]; then
    [ ! -d "${OC_NGINX_DIR:-/etc/nginx}" ] || $SUDO /usr/bin/python3 "$APP_DIR/scripts/nginx_button.py" remove || true
    rm -f "$UI_LINK"
    echo "Removed link: $UI_LINK"
fi
BRIDGE_LINK="$OWNER_HOME/.local/bin/oc-bridge"
if [ -L "$BRIDGE_LINK" ] && [ "$(readlink "$BRIDGE_LINK")" = "$APP_DIR/bin/oc-bridge" ]; then
    rm -f "$BRIDGE_LINK"
    echo "Removed link: $BRIDGE_LINK (the bridge folder ~/printer_data/bridge is kept)"
fi
SYS_BRIDGE_LINK="${OC_SYS_BIN:-/usr/local/bin}/oc-bridge"
if [ -L "$SYS_BRIDGE_LINK" ] && [ "$(readlink "$SYS_BRIDGE_LINK")" = "$APP_DIR/bin/oc-bridge" ]; then
    $SUDO rm -f "$SYS_BRIDGE_LINK" || true
fi
OC_KLIPPER_CONFIG="$OWNER_HOME/printer_data/config" sh "$APP_DIR/scripts/klipper-sections.sh" remove || true
echo "Plugin files removed. config.json, printer data and sudoers rules were preserved."

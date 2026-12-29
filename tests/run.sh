#!/bin/bash
# Installs/uninstalls the plugin in a throw-away HOME with stubbed systemctl/sudo. Run as root (uses "nobody") or as a normal user.
set -uo pipefail
HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
W="$(mktemp -d /tmp/octest.XXXXXX)"
trap 'rm -rf "$W"' EXIT
fails=0
ok()  { echo "PASS $*"; }
bad() { echo "FAIL $*"; fails=$((fails + 1)); }
check() { local n="$1"; shift; if "$@"; then ok "$n"; else bad "$n"; fi; }

cp -r "$HERE" "$W/plugin"
H="$W/home"; C="$H/printer_data/config"; S="$W/systemd"; SD="$W/sudoers.d"; STUB="$W/stubs"; LOG="$W/systemctl.log"
mkdir -p "$C" "$S" "$SD" "$STUB" "$W/sysbin"
printf '#!/bin/sh\necho "$*" >> "$SYSTEMCTL_LOG"\n[ "$1" = cat ] && exit 1\nexit 0\n' > "$STUB/systemctl"
printf '#!/bin/sh\ncase "$1" in -n) shift; [ "$1" = -l ] && exit 1 ;; esac\nexec "$@"\n' > "$STUB/sudo"
printf '#!/bin/sh\nexit 0\n' > "$STUB/visudo"
printf '#!/bin/sh\nexit 0\n' > "$STUB/journalctl"
cat > "$STUB/install" <<'STUBEOF'
#!/bin/bash
args=(); while [ $# -gt 0 ]; do case "$1" in -o|-g) shift 2 ;; *) args+=("$1"); shift ;; esac; done
exec /usr/bin/install "${args[@]}"
STUBEOF
chmod 755 "$STUB"/*
if [ "$(id -u)" -eq 0 ]; then U=nobody; else U="$(id -un)"; fi
chown -R "$U" "$W" 2>/dev/null; chmod -R a+rX "$W"
run() { local s="$1"; shift
    local cmd=(env "PATH=$STUB:$PATH" "SYSTEMCTL_LOG=$LOG" "OC_HOME=$H" "OC_SYSTEMD_DIR=$S" "OC_SUDOERS_DIR=$SD" "OC_START_WAIT=0" "OC_SYS_BIN=$W/sysbin" "OC_NGINX_DIR=$W/nginx" "$@" bash "$W/plugin/$s")
    if [ "$(id -u)" -eq 0 ]; then runuser -u "$U" -- "${cmd[@]}"; else "${cmd[@]}"; fi; }

for f in "$HERE"/*.sh "$HERE"/scripts/*.sh; do sh -n "$f" && ok "POSIX syntax $(basename "$f")" || bad "POSIX syntax $f"; done
python3 -I -c "import json;d=json.load(open('$HERE/opencreator-plugin.json'));assert d['requires']['modes']==['sbc'] and d['startup'][0]['exec']=='scripts/start.sh' and d['startup'][0]['type']=='service'" && ok "manifest" || bad "manifest"
PYTHONPATH="$HERE/backend" python3 "$HERE/tests/test_local_plugin_links.py" && ok "local plugin links" || bad "local plugin links"
python3 "$HERE/tests/test_plugins.py" && ok "dashboard plugins" || bad "dashboard plugins"
python3 -B "$HERE/tests/test_routes.py" && ok "every address of the dashboard answers" || bad "every address of the dashboard answers"
check "monitor routes the plugin API" bash -c "grep -q '/api/sbc-plugins/job-status' '$HERE/klipper_mode_monitor.py' && grep -q 'startswith(\"/api/sbc-plugins/\")' '$HERE/klipper_mode_monitor.py' && ! grep -rq 'custom-projects\|oc_tunneled_component' '$HERE'/*.py '$HERE'/backend '$HERE'/frontend"

# old broken integration link (project used to live in printer_data/config/klipper_mode_monitor)
mkdir -p "$H/opencreator-ui"; ln -s "$C/klipper_mode_monitor/integration/opencreator-inject.js" "$H/opencreator-ui/opencreator-inject.js"
chown -R "$U" "$H" 2>/dev/null

# fresh install: config.json is created
run install.sh >"$W/o.txt" 2>&1; rc=$?; check "install exits 0" test $rc -eq 0; [ $rc -eq 0 ] || cat "$W/o.txt"
check "config.json created with .local default" grep -q '"creator_ip": "opencreatorsoc.local"' "$C/config.json"
check "no systemd unit (oc-plugin runs it)" test ! -e "$S/klipper-mode-monitor.service"
check "sudoers has both restart rules" bash -c "grep -q 'systemctl restart klipper.service' '$SD/klipper-mode-monitor-$U' && grep -q 'restart --no-block KlipperScreen.service' '$SD/klipper-mode-monitor-$U'"
check "service lifecycle left to oc-plugin" bash -c "! grep -Eq 'enable klipper-mode-monitor.service|restart klipper-mode-monitor.service' '$LOG'"
check "bridge folders created" bash -c "test -d '$H/printer_data/bridge/data' && test -d '$H/printer_data/bridge/cmd'"
check "oc-bridge linked" test "$(readlink "$H/.local/bin/oc-bridge")" = "$W/plugin/bin/oc-bridge"
check "oc-bridge in system bin" test "$(readlink "$W/sysbin/oc-bridge")" = "$W/plugin/bin/oc-bridge"
check "bridge data put/get" bash -c "HOME='$H' python3 '$W/plugin/bin/oc-bridge' --local put t 1 && test \"\$(HOME='$H' python3 '$W/plugin/bin/oc-bridge' --local get t)\" = 1"
check "marker written" grep -qx "$U" "$W/plugin/.installed-user"
check "config.json owned by installing user" test "$(stat -c %U "$C/config.json")" = "$U"

check "integration link points to the plugin" test "$(readlink "$H/opencreator-ui/opencreator-inject.js")" = "$W/plugin/integration/opencreator-inject.js"
check "integration link resolves" test -f "$H/opencreator-ui/opencreator-inject.js"

check "Klipper sections in config/mode-monitor" test "$(ls "$C/mode-monitor" | tr '\n' ' ')" = "mode-monitor.cfg opencreator_notifier.cfg "
printf '[gcode_macro X]\ngcode: G28\n' > "$C/mode-monitor/other.cfg"; chown "$U" "$C/mode-monitor/other.cfg"

# the folder of an old Mode Monitor in config: removed, kept when it holds something else
X="$C/klipper_mode_monitor"; mkdir -p "$X"; echo '{}' > "$X/config.json"; echo x > "$X/mine.bak"; chown -R "$U" "$X"
run update.sh >"$W/o2.txt" 2>&1; check "old folder with other files kept, and said" bash -c "test -f '$X/mine.bak' && test -f '$X/config.json' && grep -q 'holds other files' '$W/o2.txt'"
rm -f "$X/mine.bak"; run update.sh >"$W/o2.txt" 2>&1; check "old folder removed" bash -c "test ! -e '$X' && test -f '$C/config.json' && grep -q 'no longer used' '$W/o2.txt'"

# existing config is preserved on reinstall/update
printf '{\n    "creator_ip": "192.168.1.194"\n}\n' > "$C/config.json"
run update.sh >/dev/null 2>&1; check "update exits 0" test $? -eq 0
check "existing config preserved" grep -q '192.168.1.194' "$C/config.json"

# dashboard finds config.json although the project is not under printer_data/config
check "dashboard reads ~/printer_data/config/config.json" bash -c "cd '$W/plugin/backend' && HOME='$H' PYTHONDONTWRITEBYTECODE=1 python3 -I -c 'import sys; sys.path.insert(0,\".\"); import dashboard_server as d; assert d.CREATOR_API==\"http://192.168.1.194:8765\", d.CREATOR_API'"

# bad config is refused
printf '{"creator_ip": "bad host!"}\n' > "$C/config.json"
run install.sh >/dev/null 2>&1; check "invalid creator_ip refused" test $? -ne 0
printf '{"creator_ip": "192.168.1.194"}\n' > "$C/config.json"

# OC_CREATOR_IP on a fresh config
rm -f "$C/config.json"; run install.sh OC_CREATOR_IP=10.0.0.5 >/dev/null 2>&1
check "OC_CREATOR_IP used for a fresh config" grep -q '10.0.0.5' "$C/config.json"

# uninstall
echo someoneelse > "$W/plugin/.installed-user"
run uninstall.sh >/dev/null 2>&1; check "uninstall refuses a different installing user" test $? -ne 0
echo "$U" > "$W/plugin/.installed-user"
run uninstall.sh >/dev/null 2>&1; check "uninstall exits 0" test $? -eq 0
check "unit removed" test ! -e "$S/klipper-mode-monitor.service"
check "marker removed" test ! -e "$W/plugin/.installed-user"
check "integration link removed" test ! -L "$H/opencreator-ui/opencreator-inject.js"
check "oc-bridge link removed, bridge folder kept" bash -c "test ! -L '$H/.local/bin/oc-bridge' && test -d '$H/printer_data/bridge/data'"
check "own Klipper sections removed, the others kept" test "$(ls "$C/mode-monitor")" = other.cfg
check "config.json and sudoers kept" bash -c "test -f '$C/config.json' && test -f '$SD/klipper-mode-monitor-$U'"
check "uninstall did not prompt (non-interactive)" bash -c "! grep -qi 'type remove' '$W/o.txt'"

echo
[ "$fails" -eq 0 ] && echo "ALL OK" || { echo "$fails FAILURES"; exit 1; }

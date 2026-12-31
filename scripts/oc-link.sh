#!/bin/sh
# oc-link.sh: links the Creator and the SBC with OpenCreator's own "oc-plugin link", from either of the two.
# The same file is in api-server and oc-tunneled-mode-monitor; run by install / update, or by hand:
#   sh scripts/oc-link.sh [--ask]        (--ask: also if the answer was no before)
#
# It types for you what https://opencreatorcfw.github.io/cfw/rpi-klipper/link/ explains: the Creator makes the key, the
# SBC gets it. The key goes through SSH only: never on a command line, on the screen or in a file of this plugin.
#
# Does nothing when they are already linked (they do it by themselves over the USB cable), during a print or without a
# terminal. In SoC mode an OpenCreator older than 2026-12-31 refuses: nothing is changed then. It always exits 0.
# With the link the plugins find each other without mDNS, and what they write on the other machine is signed.
# OC_PEER_OUT=file: the answers already given to oc-peer.sh. OC_LINK_YES=1: the user has just given the SBC to use, no question.
set -u

SOC_ROOT=/usr/data/opencreator
PATH="$PATH:/usr/local/bin:/opt/bin:/opt/sbin"; export PATH
[ "${OC_NO_PEER:-}" != 1 ] || exit 0
# whatever happens here, the SSH connection that oc-peer.sh left open is closed at the end
CTL="/tmp/.oc-ssh-$(id -u)"
close_ssh() {
    [ -d "$CTL" ] && [ ! -L "$CTL" ] && [ -O "$CTL" ] || return 0
    for c in "$CTL"/*; do [ ! -S "$c" ] || ssh -o ControlPath="$c" -O exit peer >/dev/null 2>&1 || true; done
}
trap close_ssh EXIT

if [ -d "$SOC_ROOT" ]; then
    SIDE=soc; OCP="$SOC_ROOT/plugin-manager/oc-plugin"
    PLUGINS="$SOC_ROOT/plugins"; NO="$SOC_ROOT/.oc-link-no"
    PEER_NAME=SBC; PEER_MDNS=opencreatorsbc.local; PEER_USER=pi
else
    SIDE=sbc; OCP="$(command -v oc-plugin 2>/dev/null)" || exit 0
    PLUGINS="${OC_PLUGINS_DIR:-}"; NO="$HOME/printer_data/.oc-link-no"
    [ -n "$PLUGINS" ] || PLUGINS="$(dirname "$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)")"
    PEER_NAME="Creator 5 (SoC)"; PEER_MDNS=opencreatorsoc.local; PEER_USER=opencreator
fi
if ( : < /dev/tty > /dev/tty ) 2>/dev/null; then :; else exit 0; fi
say() { printf '%s\n' "$*" > /dev/tty; [ -t 1 ] || printf '%s\n' "$*"; }
ask() { printf '%s [%s]: ' "$1" "$2" > /dev/tty; ANSWER=""; read -r ANSWER < /dev/tty || ANSWER=""; [ -n "$ANSWER" ] || ANSWER="$2"; }
ocp() { if [ "$SIDE" = soc ]; then sh "$OCP" "$@"; else "$OCP" "$@"; fi; }

ocp link --help >/dev/null 2>&1 || exit 0                   # an oc-plugin from before the link
HAD=0; [ ! -f "$PLUGINS/.link.json" ] || HAD=1               # a link that someone is making by hand is left alone
LINKED="$(ocp link 2>&1 < /dev/null)" 2>/dev/null
# on the Creator that command also starts a new link, when there is none: undone below if it is not completed
case "$LINKED" in "Linked with"*) echo "[OK] $LINKED"; exit 0 ;; "error: linked, but"*|*"only a tunneled"*) echo "$LINKED"; exit 0 ;; esac
undo() { [ "$SIDE" != soc ] || [ "$HAD" = 1 ] || ocp link --remove >/dev/null 2>&1 || true; }
if [ -f "$NO" ] && [ "${1:-}" != --ask ]; then undo; exit 0; fi

# ---- the question ---------------------------------------------------------------------------------------------
P_HOST=""; P_USER=""; P_PORT=""
if [ -n "${OC_PEER_OUT:-}" ] && [ -f "$OC_PEER_OUT" ]; then
    grep -q '^PEER=yes$' "$OC_PEER_OUT" || { undo; exit 0; }
    P_HOST="$(sed -n 's/^HOST=//p' "$OC_PEER_OUT")"; P_USER="$(sed -n 's/^USER=//p' "$OC_PEER_OUT")"
    P_PORT="$(sed -n 's/^PORT=//p' "$OC_PEER_OUT")"
fi
say ""
say "===== Link the printer and the SBC ====="
say "OpenCreator's link lets each of the two find the other and manage its plugins, without SSH."
say "Whoever has its key can manage the plugins on both, on the printer as root. It can be undone: oc-plugin link --remove"
if [ "${OC_LINK_YES:-}" = 1 ]; then ANSWER=y; else ask "Link the printer and the SBC?" Y/n; fi      # just asked for the SBC
case "$ANSWER" in n|N|no|NO|No) : > "$NO" 2>/dev/null; undo; say "Not linked. To do it later: sh $0 --ask"; exit 0 ;; esac
rm -f "$NO"
if [ -z "$P_HOST" ]; then
    P_HOST="$(sed -n 's/.*"address"[[:space:]]*:[[:space:]]*"\([0-9.]*\)".*/\1/p' "$PLUGINS/.link.json" 2>/dev/null | head -n 1)"
    [ -n "$P_HOST" ] || P_HOST="$( { avahi-resolve-host-name -4 "$PEER_MDNS" || resolvectl query -4 --legend=no "$PEER_MDNS" ||
        getent ahostsv4 "$PEER_MDNS"; } 2>/dev/null | grep -Eo '[0-9]{1,3}(\.[0-9]{1,3}){3}' | head -n 1)"
    ask "$PEER_NAME IP address" "$P_HOST"; P_HOST="$ANSWER"
fi
if [ -z "$P_USER" ]; then
    ask "$PEER_NAME user name" "$PEER_USER"; P_USER="$ANSWER"
    ask "SSH port" 22; P_PORT="$ANSWER"
fi
case "$P_HOST" in ''|-*|*[!A-Za-z0-9.-]*) undo; say "ERROR: IP address not valid."; exit 0 ;; esac
case "$P_USER" in ''|-*|*[!A-Za-z0-9._-]*) undo; say "ERROR: user name not valid."; exit 0 ;; esac
case "$P_PORT" in ''|*[!0-9]*|??????*) undo; say "ERROR: SSH port not valid."; exit 0 ;; esac

# ---- the link -------------------------------------------------------------------------------------------------
SSH_KEEP=""                                                 # the connection that oc-peer.sh left open, if any
if ssh -V 2>&1 | grep -q OpenSSH && [ -d "$CTL" ] && [ ! -L "$CTL" ] && [ -O "$CTL" ]; then
    SSH_KEEP="-o ControlMaster=auto -o ControlPersist=60 -o ControlPath=$CTL/%C"
fi
# shellcheck disable=SC2086
there() { ssh $SSH_KEEP -p "$P_PORT" -l "$P_USER" "$P_HOST" "$1" 2> /dev/tty; }     # the password is asked on the terminal
key() { sed -n 's/^ *\(\([0-9a-f]\{4\}-\)\{7\}[0-9a-f]\{4\}\) *$/\1/p' | head -n 1; }
# Run on the SBC, the key on stdin: the service of the link on the printer has just been started, and needs a while to answer
# shellcheck disable=SC2016
TRY='read -r K; n=0
while :; do
    R="$(printf "%s\n" "$K" | oc-plugin link "$AT" 2>&1)"
    case "$R" in *refused*|*"timed out"*|*unreachable*) n=$((n + 1)); [ "$n" -ge 14 ] || { sleep 3; continue; } ;; esac
    break
done
printf "%s\n" "$R"'
if [ "$SIDE" = soc ]; then
    KEY="$(printf '%s\n' "$LINKED" | key)"
    ME="$(ip -4 route get "$P_HOST" 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p' | head -n 1)"
    [ -n "$KEY" ] && [ -n "$ME" ] || { undo; say "WARNING: not linked: oc-plugin link gave no key, or no network address here"; exit 0; }
    OUT="$(printf '%s\n' "$KEY" | there "PATH=/usr/local/bin:\$PATH; AT=$ME; $TRY")"
else
    # on the Creator only root manages the plugins; the user "opencreator" is root already
    MAKE="PATH=\$PATH:/opt/bin; O=$SOC_ROOT/plugin-manager/oc-plugin; [ \"\$(id -u)\" = 0 ] && exec sh \$O link 2>&1; echo not root"
    OUT="$(there "$MAKE" < /dev/null)"
    KEY="$(printf '%s\n' "$OUT" | key)"
    [ -z "$KEY" ] || OUT="$(printf '%s\n' "$KEY" | AT="$P_HOST" sh -c "$TRY")"
fi
KEY=""
case "$OUT" in
    *"Linked with"*) say "[OK] The printer and the SBC are linked. Try: oc-plugin --on $([ "$SIDE" = soc ] && echo sbc || echo printer) list" ;;
    *"invalid choice"*|*"not found"*) undo; say "WARNING: not linked: the oc-plugin on the $PEER_NAME is too old for the link. Update it, then: sh $0" ;;
    *) undo; say "WARNING: not linked: $(printf '%s\n' "$OUT" | tail -n 1)"
       say "By hand: https://opencreatorcfw.github.io/cfw/rpi-klipper/link/" ;;
esac
exit 0

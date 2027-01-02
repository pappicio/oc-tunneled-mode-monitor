#!/bin/sh
# "Add printer" of the dashboard, for an SBC that was set up before the printer: the API Server is installed on the printer over
# SSH if it is missing or old, and the two machines are linked. By hand:  sh scripts/add-printer.sh
# Afterwards the Mode Monitor finds the printer by itself, with OpenCreator's link.
set -u
HERE="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
OC_PEER_OUT="$(mktemp)" || exit 1
OC_PEER_KEEP=1; export OC_PEER_OUT OC_PEER_KEEP       # one password for the two steps
trap 'rm -f "$OC_PEER_OUT"' EXIT
sh "$HERE/oc-peer.sh" sbc
PEER="$(sed -n 's/^PEER=//p' "$OC_PEER_OUT")"
sh "$HERE/oc-link.sh"                                 # it also closes the SSH connection
case "$PEER" in
    yes) echo; echo "The printer is ready. Close this window: its plugins appear within a minute." ;;
    no) echo; echo "Nothing was added." ;;
    *) echo; echo "ERROR: the printer was not added, see the messages above."; exit 1 ;;
esac

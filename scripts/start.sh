#!/bin/sh
cd "$(dirname "$0")/.." || exit 1
# some routers lose an answer when the IPv4 and the IPv6 of a site are asked together ("Could not resolve host"): one at a time,
# here and in what the buttons Install and Update start
export RES_OPTIONS="${RES_OPTIONS:-single-request-reopen timeout:2 attempts:5}"
exec /usr/bin/python3 -u klipper_mode_monitor.py

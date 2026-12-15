#!/bin/sh
cd "$(dirname "$0")/.." || exit 1
exec /usr/bin/python3 -u klipper_mode_monitor.py

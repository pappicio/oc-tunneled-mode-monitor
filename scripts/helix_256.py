#!/usr/bin/env python3
"""HelixScreen on a printer with 256 MB of memory: says that it is too big and, on a terminal, asks whether to remove it. Run by install.sh.
The same question as install.sh of the API Server: answered once, on either machine. Never fails the installer."""
import json
import os
import sys
import time
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))
import oc_net  # noqa: E402


def ask(ip, what):
    request = urllib.request.Request("http://%s:8765/api/cmd/oc-screen" % ip, what.encode(), {"Content-Type": "text/plain"})
    with oc_net.send(request, timeout=20) as answer:
        got = json.load(answer)
    if got.get("success") is not True:
        raise OSError(str(got.get("stderr") or "no answer").strip())
    return str(got.get("stdout") or "").strip()


def main():
    ip = oc_net.known(oc_net.OTHER)
    if not ip:
        return
    now = json.loads(ask(ip, "status"))
    if now.get("small_memory") is not True or "helix" not in now.get("installed", []) or now.get("keep_helix"):
        return
    print("WARNING: the printer has 256 MB of memory. HelixScreen is not recommended on it: it can run the printer out of memory.")
    try:
        tty = open("/dev/tty", "r+b", buffering=0)
    except OSError:
        print('It should be uninstalled: use the button "Uninstall Helix to free RAM" in the dashboard.')
        return
    with tty:
        tty.write(b"HelixScreen is installed on the printer, which has only 256 MB of memory: it should be uninstalled.\n"
                  b"Uninstall HelixScreen now? [Y/n]: ")
        line = tty.readline()
    if not line or line.strip().lower() in (b"n", b"no"):
        ask(ip, "keep-helix")
        print('HelixScreen stays, at your own risk. To uninstall it later: the button "Uninstall Helix to free RAM" in the dashboard.')
        return
    ask(ip, "remove-helix")
    for _ in range(80):
        time.sleep(3)
        now = json.loads(ask(ip, "status"))
        if not now.get("busy"):
            break
    print(now.get("last") or "done")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as exc:
        print("HelixScreen not checked: %s" % exc)

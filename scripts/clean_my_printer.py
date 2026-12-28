#!/usr/bin/env python3
"""my-printer.cfg without what is now in config/mode-monitor (or in another plugin's own config).   clean_my_printer.py FILE

Only sections that call the Mode Monitor: others with the same names, written by the user, stay."""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from move_sections import save, without     # noqa: E402

CMD, MACRO = "gcode_shell_command ", "gcode_macro "


def clean(text):
    done = []
    groups = [("SOC_MODE", ":8765/api/", [CMD + "oc_soc_mode", MACRO + "SOC_MODE"])]
    for name in ("grumpy", "helix", "happy"):
        both = [CMD + "switch_" + name, MACRO + "SCREEN_" + name.upper()]
        groups += [("SCREEN_" + name.upper(), ":8765/api/screen/", both), ("switch_" + name, ":8765/api/screen/", both[:1])]
    for name, url, sections in groups:
        if name.startswith("switch_") and re.search(r"(?m)^\[gcode_macro +SCREEN_%s\]" % name[7:].upper(), text):
            continue        # a macro of the user's own needs it
        text, cut = without(text, sections, url)
        done += [name] if cut else []
    # both notifiers' configs already load it, without failing when it is not there
    text, cut = without(text, [], None, "notifier/notifier.cfg")
    done += ["[include notifier/notifier.cfg]"] if cut else []
    if done:
        text = re.sub(r"(?m)^# BEGIN display-manager[ \t\r]*\n\s*# END display-manager[ \t\r]*\n?", "", text)
    return text, done


def main():
    path = os.path.realpath(sys.argv[1])
    if not os.path.isfile(path):
        return
    with open(path, encoding="utf-8", errors="surrogateescape", newline="") as f:
        old = f.read()
    new, done = clean(old)
    if new != old:
        save(path, new, "mode-monitor")
        print("my-printer.cfg: %s no longer there, now in the plugins' own configs" % ", ".join(done))


if __name__ == "__main__":
    main()

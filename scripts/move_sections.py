#!/usr/bin/env python3
"""Takes out of my-printer.cfg what a plugin now has in its own Klipper config.

  move_sections.py FILE TAG [--if TEXT] [--include NAME] SECTION...

A SECTION ("gcode_macro NAME") goes with its options, up to the next section or to a comment at the start of a line. With --if, only
when all the sections are there and one of their options has TEXT: a section of the same name written by the user stays.
--include NAME: the line [include NAME] too. A copy FILE.bak.TAG-<date> is written only when something changes."""
import argparse
import os
import re
import shutil
import sys
import time


def header(line):
    m = re.match(r"\[([^\]]+)\]\s*(?:[#;].*)?$", line)
    return " ".join(m.group(1).split()) if m else None


def spans(lines, wanted):
    out, i = [], 0
    while i < len(lines):
        name = header(lines[i])
        if name in wanted:
            end = i + 1
            while end < len(lines) and header(lines[end]) is None and lines[end][:1] not in ("#", ";"):
                end += 1
            out.append((i, end, name))
            i = end
        else:
            i += 1
    return out


def without(text, sections, only_if=None, include=None):
    lines = text.splitlines(True)
    found = spans(lines, sections)
    if only_if and ({n for _s, _e, n in found} != set(sections) or not any(only_if in l for s, e, _n in found for l in lines[s:e])):
        found = []
    drop = {i for s, e, _n in found for i in range(s, e)}
    if include:
        drop |= {i for i, l in enumerate(lines) if header(l) == "include " + include}
    out = []
    for i, line in enumerate(lines):
        if i in drop:
            continue
        # where something was cut: not two empty lines, nor two dividers with nothing in between
        if i and i - 1 in drop:
            before = [l for l in out if l.strip()][-1:]
            rule = re.match(r"#{20,}\s*$", line)
            if rule and before and before[0].strip() == line.strip():
                continue
            if not line.strip() and out and not out[-1].strip():
                continue
        out.append(line)
    return "".join(out), len(drop)


def save(path, new, tag):
    shutil.copy2(path, "%s.bak.%s-%s" % (path, tag, time.strftime("%Y%m%d-%H%M%S")))
    st = os.stat(path)
    tmp = path + ".oc-new"
    with open(tmp, "w", encoding="utf-8", errors="surrogateescape", newline="") as f:
        f.write(new)
        f.flush()
        os.fsync(f.fileno())
    os.chmod(tmp, st.st_mode & 0o7777)
    if os.geteuid() == 0:
        os.chown(tmp, st.st_uid, st.st_gid)
    os.replace(tmp, path)


def main():
    p = argparse.ArgumentParser(usage=__doc__)
    p.add_argument("file")
    p.add_argument("tag")
    p.add_argument("--if", dest="only_if")
    p.add_argument("--include")
    p.add_argument("sections", nargs="*")
    a = p.parse_args()
    path = os.path.realpath(a.file)
    if not os.path.isfile(path):
        return
    with open(path, encoding="utf-8", errors="surrogateescape", newline="") as f:
        old = f.read()
    new, cut = without(old, a.sections, a.only_if, a.include)
    if not cut:
        return
    save(path, new, a.tag)
    print("%s: %s moved to the plugin's own config" % (os.path.basename(path), ", ".join(a.sections) or "[include %s]" % a.include))


if __name__ == "__main__":
    sys.exit(main())

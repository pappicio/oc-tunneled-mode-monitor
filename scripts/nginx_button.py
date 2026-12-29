#!/usr/bin/env python3
"""The OpenCreator button in Fluidd and Mainsail: nginx adds the script to their page. Run as root.

  nginx_button.py add SCRIPT      SCRIPT: the file of the button. Every site of nginx that serves Fluidd or Mainsail and has no button
                                  gets it; what is already there is not touched
  nginx_button.py remove          takes away only the lines written by this file

The files are saved in /var/backups/opencreator-nginx first. If nginx does not accept the result, they are put back."""
import glob
import os
import re
import shutil
import subprocess
import sys
import time

ETC = os.environ.get("OC_NGINX_DIR") or "/etc/nginx"
BACKUPS = os.environ.get("OC_NGINX_BACKUPS") or "/var/backups/opencreator-nginx"
MARK = "# OpenCreator button"
NAME = "opencreator-inject.js"
PATH = os.environ.get("PATH", "") + ":/usr/sbin:/sbin"


def nginx(*args):
    r = subprocess.run([shutil.which("nginx", path=PATH) or "nginx"] + list(args), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       universal_newlines=True)
    return r.returncode, r.stdout


def blank(text):
    """The same text with comments and strings turned into spaces: braces and words can be looked for in it"""
    def spaces(m):
        return re.sub(r"[^\n]", " ", m.group(0))
    return re.sub(r"""#[^\n]*|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'""", spaces, text)


def close_of(clean, start):
    """Where the block opened by the { at start ends"""
    depth = 0
    for i in range(start, len(clean)):
        if clean[i] == "{":
            depth += 1
        elif clean[i] == "}":
            depth -= 1
            if not depth:
                return i
    raise ValueError("a { is not closed")


def web_ui(clean):
    """Does this server block serve Fluidd or Mainsail?"""
    for root in re.findall(r"(?:^|[;{}\s])root\s+([^;\s]+)\s*;", clean):
        try:
            with open(os.path.join(root, "index.html"), encoding="utf-8", errors="replace") as f:
                title = re.search(r"<title>\s*(fluidd|mainsail)", f.read(65536), re.I)
        except OSError:
            continue
        if title:
            return title.group(1).capitalize()
    return None


def add(text, script):
    """(new text, [names of the pages that get the button])"""
    done, at = [], 0
    while True:
        clean = blank(text)
        m = re.compile(r"(?:^|[;}\s])server\s*(\{)").search(clean, at)
        if not m:
            return text, done
        a, z = m.start(1), close_of(clean, m.start(1))
        at = a + 1
        uncommented = re.sub(r"#[^\n]*", "", text[a:z])
        name = web_ui(clean[a:z])
        if not name or NAME in uncommented:
            continue
        filters = "sub_filter '</body>' '<script src=\"/%s\"></script></body>'; sub_filter_once on;" % NAME
        serve = ('    location = /%s { alias "%s"; default_type application/javascript; add_header Cache-Control "no-store"; } %s\n'
                 % (NAME, script, MARK))
        page = re.compile(r"location\s*=\s*/index\.html\s*(\{)").search(clean, a, z)
        if page:
            inside = clean[page.start(1):close_of(clean, page.start(1))]
            if "sub_filter_once" in inside:
                filters = filters.replace(" sub_filter_once on;", "")
        else:
            serve += '    location = /index.html { %s add_header Cache-Control "no-store, no-cache, must-revalidate"; } %s\n' % (filters, MARK)
        # from the end to the beginning, so the positions stay good
        line = text.rfind("\n", 0, z) + 1
        end = line if not text[line:z].strip() else z
        text = text[:end] + ("" if end == line else "\n") + serve + text[end:]
        if page:
            k = page.start(1) + 1
            text = text[:k] + "\n        %s %s" % (filters, MARK) + ("" if text[k:k + 1] in "\r\n" else "\n") + text[k:]
        done.append(name)


def remove(text):
    kept = [line for line in text.splitlines(True) if not line.rstrip().endswith(MARK)]
    return "".join(kept), []


def main(a):
    if a[:1] == ["add"] and len(a) == 2 and not re.search(r'["\\\n$]', a[1]):
        change = lambda text: add(text, a[1])
    elif a == ["remove"]:
        change = remove
    else:
        print(__doc__, file=sys.stderr)
        return 2
    files = sorted({os.path.realpath(p) for p in glob.glob(ETC + "/sites-enabled/*") + glob.glob(ETC + "/conf.d/*.conf")})
    new, pages = {}, []
    for path in files:
        try:
            with open(path, encoding="utf-8", newline="") as f:
                old = f.read()
            text, names = change(old)
        except (OSError, ValueError) as e:
            print("%s: left as it is (%s)" % (path, e))
            continue
        if text != old:
            new[path] = (old, text)
            pages += names
    if not new:
        print("nginx: nothing to change")
        return 0
    try:
        if a[0] == "add" and "http_sub_module" not in nginx("-V")[1]:
            print("WARNING: this nginx cannot add the button to the page (no http_sub_module)")
            return 1
        code, said = nginx("-t")
    except OSError as e:
        print("WARNING: nginx does not run (%s): nothing was changed" % e)
        return 1
    if code:
        print("WARNING: the configuration of nginx already has an error: nothing was changed\n" + said)
        return 1

    def write(which):
        for path, texts in new.items():
            with open(path, "w", encoding="utf-8", newline="") as f:      # same file: owner, mode and links stay
                f.write(texts[which])

    folder = os.path.join(BACKUPS, time.strftime("%Y%m%d-%H%M%S"))
    os.makedirs(folder, exist_ok=True)
    for path in new:
        shutil.copy2(path, os.path.join(folder, path.strip("/").replace("/", "_")))
    try:
        write(1)
        code, said = nginx("-t")
    except OSError as e:
        code, said = 1, str(e)
    if code:
        write(0)
        print("WARNING: nginx refused the change, everything is as before\n" + said)
        return 1
    if subprocess.run(["systemctl", "reload", "nginx"]).returncode:
        print("WARNING: nginx not reloaded: sudo systemctl reload nginx")
    print("OK: OpenCreator button in %s" % " and ".join(pages) if pages else "OK: OpenCreator button removed from nginx")
    print("Changed: %s (before: %s)" % (", ".join(new), folder))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

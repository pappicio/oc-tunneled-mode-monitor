#!/usr/bin/env python3
"""OpenCreator plugins installed on the SBC (oc-plugin) and its plugin manager (OpenCreator's own,
from opencreator-tunnel, or the OC plugin manager for SBC), for the Dashboard: list, GitHub check, update, install.

Actions that may use sudo run as a separate systemd unit (it survives when oc-plugin
restarts this monitor) with the user's password, which stays in a RAM file only while
the job runs.
"""
import json
import os
import pwd
import re
import secrets
import shlex
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlparse
from urllib.request import Request, urlopen

import bridge
import oc_net

MANIFEST = "opencreator-plugin.json"


def plugins_dir():
    """The folder oc-plugin uses: ~/opencreator-plugins with OpenCreator's own manager, unless told otherwise,
    ~/printer_data/plugins with ours. Whichever it is, this plugin is in it."""
    here = Path(__file__).resolve().parents[1]
    if os.environ.get("OC_PLUGINS_DIR"):
        return Path(os.environ["OC_PLUGINS_DIR"])
    if here.name == "oc-tunneled-mode-monitor" and here.parent.name in ("plugins", "opencreator-plugins"):
        return here.parent
    return Path.home() / "printer_data" / "plugins"


PLUGINS_DIR = plugins_dir()
PM_ID = "oc-plugin-manager-for-SBC"
PM_NAME = "OC plugin manager for SBC"
PM_URL = "https://github.com/pappicio/oc-plugin-manager-for-SBC-"
PM_DIR = Path.home() / "oc-plugin-manager-for-SBC"
PM_APP = Path.home() / "oc-plugin-manager"
TUNNEL_DIR = Path.home() / "opencreator-tunnel"
TUNNEL_URL = "https://github.com/FlashForge-C5-Modding-Group/opencreator-tunnel"
OFFICIAL_MARK = "Written by OpenCreator's pi/plugin-manager/install.sh"
MDNS_ID = "oc-tunneled-mdns"
ESSENTIAL = ("oc-tunneled-mode-monitor",)      # the others stand on them: never removed from the pages
MY_PLUGINS = Path(__file__).resolve().parents[1] / "my_tunneled_plugins.json"
CACHE_SECONDS = 600
REMOTE_KEYS = ("no_repo", "remote_reachable", "remote_commit", "remote_message", "remote_version",
               "updates_available", "local_ahead", "comparison_status", "error")

_lock = threading.Lock()
_job_lock = threading.Lock()
_cache = {"time": 0, "plugins": None, "stamp": None}


# ---- git / GitHub ----------------------------------------------------------------

def git(path, *args, timeout=5):
    try:
        r = subprocess.run(["git", "-C", str(path), *args], capture_output=True, text=True,
                           timeout=timeout, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
        return r.stdout.strip() if r.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def github_repository(url):
    """(owner, repo) of a github.com URL (https or git@), else None."""
    if not isinstance(url, str):
        return None
    m = re.match(r"^git@github\.com:([^/]+)/(.+?)(\.git)?/?$", url.strip())
    if m:
        return m.group(1), m.group(2)
    try:
        parsed = urlparse(url.strip())
        if parsed.hostname not in ("github.com", "www.github.com"):
            return None
        parts = parsed.path.strip("/").removesuffix(".git").split("/")
        return (parts[0], parts[1]) if len(parts) == 2 and all(parts) else None
    except (TypeError, ValueError):
        return None


def github_api(path):
    req = Request("https://api.github.com" + path,
                  headers={"Accept": "application/vnd.github+json", "User-Agent": "OpenCreator-Dashboard"})
    with urlopen(req, timeout=8) as r:
        return json.loads(r.read().decode("utf-8"))


def remote_manifest_version(owner, repo, branch=None):
    for ref in ([branch] if branch else []) + ["main", "master"]:
        try:
            req = Request("https://raw.githubusercontent.com/%s/%s/%s/%s" % (quote(owner), quote(repo), quote(ref), MANIFEST),
                          headers={"User-Agent": "OpenCreator-Dashboard"})
            with urlopen(req, timeout=8) as r:
                return json.loads(r.read().decode("utf-8")).get("version")
        except (HTTPError, URLError, TimeoutError, OSError, ValueError, AttributeError):
            continue
    return None


CHECK_REF = "refs/opencreator/check"


def check_git(folder, branch, local_commit):
    """git fetch, then count commits each side. Plain git over https has no API rate limit
    (api.github.com allows 60 calls an hour without a token: a few checks used it up).
    It writes only its own ref, never the files, FETCH_HEAD or origin/*: an oc-plugin update running in the same
    moment reads those, and stopped with "Cannot fast-forward to multiple branches"."""
    try:
        r = subprocess.run(["git", "-C", str(folder), "fetch", "--quiet", "--no-write-fetch-head", "--refmap=", "origin",
                            "+refs/heads/%s:%s" % (branch, CHECK_REF)], capture_output=True,
                           text=True, timeout=30, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"remote_reachable": False, "remote_commit": None, "updates_available": None,
                "local_ahead": None, "error": "git fetch: %s" % exc}
    if r.returncode != 0:
        err = (r.stderr.strip().splitlines() or ["exit %d" % r.returncode])[-1]
        return {"remote_reachable": False, "remote_commit": None, "updates_available": None,
                "local_ahead": None, "error": "git fetch: %s" % err}
    remote = git(folder, "rev-parse", CHECK_REF)
    counts = (git(folder, "rev-list", "--left-right", "--count", "HEAD..." + CHECK_REF) or "").split()
    if not remote or len(counts) != 2:
        return {"remote_reachable": False, "remote_commit": None, "updates_available": None,
                "local_ahead": None, "error": "git: cannot compare with origin/%s" % branch}
    ahead, behind = int(counts[0]), int(counts[1])
    return {"remote_reachable": True, "remote_commit": remote,
            "remote_message": git(folder, "log", "-1", "--format=%s", CHECK_REF) or "",
            "updates_available": behind, "local_ahead": ahead,
            "comparison_status": "diverged" if ahead and behind else "behind" if behind else "ahead" if ahead else "identical",
            "error": None}


def check_github(owner, repo, branch, local_commit):
    base = "/repos/%s/%s" % (quote(owner), quote(repo))
    try:
        remote = github_api("%s/commits/%s" % (base, quote(branch, safe="")))
        out = {"remote_reachable": True, "remote_commit": remote["sha"],
               "remote_message": remote.get("commit", {}).get("message", "").splitlines()[0] if remote.get("commit") else "",
               "updates_available": 0, "local_ahead": 0, "error": None}
        if remote["sha"] != local_commit:
            cmp = github_api("%s/compare/%s...%s" % (base, local_commit, remote["sha"]))
            out["updates_available"] = cmp.get("ahead_by", 0)
            out["local_ahead"] = cmp.get("behind_by", 0)
            out["comparison_status"] = cmp.get("status")
        return out
    except (HTTPError, URLError, TimeoutError, OSError, ValueError, KeyError, IndexError) as exc:
        return {"remote_reachable": False, "remote_commit": None, "updates_available": None,
                "local_ahead": None, "error": str(exc)}


def check_version(owner, repo, local_version, branch=None):
    """For a plugin folder that is not a git checkout: compare manifest versions."""
    remote = remote_manifest_version(owner, repo, branch)
    if remote is None:
        return {"remote_reachable": False, "updates_available": None, "error": "manifest not found on GitHub"}
    newer = version_tuple(remote) > version_tuple(local_version or "0")
    return {"remote_reachable": True, "remote_version": remote, "updates_available": 1 if newer else 0,
            "local_ahead": 0, "error": None}


def version_tuple(v):
    return tuple(int(x) if x.isdigit() else 0 for x in re.split(r"[.\-+]", str(v)))


# ---- discovery -----------------------------------------------------------------------

def oc_plugin_bin():
    for p in (shutil.which("oc-plugin"), "/usr/local/bin/oc-plugin", str(PM_APP / "oc-plugin")):
        if p and os.access(p, os.X_OK):
            return p
    return None


def official_manager():
    """OpenCreator's own oc-plugin for the SBC: opencreator-updater updates it, not us."""
    try:
        return OFFICIAL_MARK in Path(oc_plugin_bin() or "/nonexistent").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False


def open_link(manifest):
    link = manifest.get("open_link") if isinstance(manifest, dict) else None
    if isinstance(link, str) and re.fullmatch(r"https?://[^\s<>\"']+", link.strip()):
        return link.strip()
    return None


def is_on(key):
    code, data = bridge.data_get(key)
    return code == 200 and data.get("value") == "1"


def switches(manifest):
    """"switches": [{"key", "label"}] of a plugin: the Dashboard draws an on/off for each. The value is "1" or "0" on the board of
    the bridge (/api/data/<key>), where the plugin reads it. Missing: off. "needs": the key of another one, shown only while that is on.
    "show": a line under it while it is on, {ip} is the address of the SBC."""
    found = []
    wanted = manifest.get("switches") if isinstance(manifest, dict) else None
    for one in (wanted if isinstance(wanted, list) else [])[:6]:
        key, label = (one.get("key"), one.get("label")) if isinstance(one, dict) else (None, None)
        if not isinstance(key, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,47}", key):
            continue
        needs = one.get("needs") if isinstance(one.get("needs"), str) else None
        show = one.get("show").strip()[:120] if isinstance(one.get("show"), str) else None
        found.append({"key": key, "needs": needs, "show": show or None, "label": label.strip()[:40] if isinstance(label, str) and label.strip() else key,
                      "on": is_on(key)})
    return found


def git_item(folder):
    """git state of a folder, or None if it is not the top of a git checkout."""
    top = git(folder, "rev-parse", "--show-toplevel")
    if not top or Path(top).resolve() != Path(folder).resolve():
        return None
    return {
        "origin": git(folder, "remote", "get-url", "origin"),
        "branch": git(folder, "branch", "--show-current"),
        "local_commit": git(folder, "rev-parse", "HEAD"),
        "dirty": bool(git(folder, "status", "--porcelain", "--untracked-files=no")),
    }


def pm_item():
    installed = oc_plugin_bin() is not None
    item = {"id": PM_ID, "name": PM_NAME, "kind": "manager", "highlight": True, "installed": installed,
            "description": "oc-plugin on the SBC: installs, updates and starts the OpenCreator plugins in tunneled mode.",
            "author": "pappicio", "repository": PM_URL, "version": None, "path": str(PM_DIR),
            "open_link": None, "branch": None, "local_commit": None, "dirty": False, "git": False}
    for k in REMOTE_KEYS:
        item.setdefault(k, None)
    item["official"] = official_manager()
    if item["official"]:       # same id: other plugins look for it to know that there is an oc-plugin
        item.update(name="OpenCreator plugin manager", author="OpenCreator", repository=TUNNEL_URL, path=str(TUNNEL_DIR),
                    description="OpenCreator's own oc-plugin for the SBC. It updates with opencreator-updater.")
        return item
    g = git_item(PM_DIR) if PM_DIR.is_dir() else None
    if g:
        item.update(g, git=True, repository=g["origin"] or PM_URL)
    return item


def _state_json():
    try:
        return json.loads((PLUGINS_DIR / "state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def item_status(pid, name):
    """running / crashing / stopped for one startup item, as oc-plugin runs it:
    pid file in .run, the runner's marker in /proc, and the last '===' line of its log
    (the runner stays alive while a crashing service is restarted every few seconds)."""
    proc = None
    try:
        proc = int((PLUGINS_DIR / ".run" / ("%s.%s.pid" % (pid, name))).read_text().strip())
        with open("/proc/%d/cmdline" % proc, "rb") as f:
            if ("oc-plugin:%s:%s" % (pid, name)).encode() not in f.read():
                proc = None
    except (OSError, ValueError):
        proc = None
    if proc is None:
        return "stopped", ""
    last = ""
    try:
        with open(PLUGINS_DIR / ".logs" / ("oc-plugin-%s-%s.log" % (pid, name)), "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 8192))
            lines = f.read().decode("utf-8", "replace").splitlines()
        marks = [l for l in lines if l.startswith("=== ")]
        last = marks[-1] if marks else ""
        if "exited" in last:
            err = [l for l in lines if l.strip() and not l.startswith("=== ")]
            return "crashing", err[-1][-200:] if err else last
    except OSError:
        pass
    return "running", ""


SHELLS = {"sh", "bash", "dash", "sleep", "sudo"}


def processes():
    """{pid: (parent, name, command line, own kB)}. Own: RssAnon + RssShmem, as the API Server of the printer."""
    out = {}
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            with open("/proc/%s/status" % entry, encoding="utf-8", errors="replace") as f:
                st = dict(line.split(":", 1) for line in f if ":" in line)
            if "RssAnon" not in st:         # kernel thread
                continue
            with open("/proc/%s/cmdline" % entry, "rb") as f:
                cmd = f.read(8192).decode("utf-8", "replace").split("\0")
            kb = {k: int(st[k].split()[0]) for k in ("RssAnon", "RssShmem")}
            out[int(entry)] = (int(st["PPid"]), st["Name"].strip(), cmd, kb["RssAnon"] + kb["RssShmem"])
        except (OSError, ValueError, KeyError):
            continue
    return out


def runs_from(pid, cmd, roots):
    """Started with a relative name, such as "python3 monitor.py" from the plugin's folder: the command line alone does not tell."""
    try:
        cwd = os.readlink("/proc/%d/cwd" % pid)
    except OSError:
        return False
    for a in cmd[:4]:
        path = os.path.normpath(os.path.join(cwd, a))
        if a and not a.startswith(("/", "-")) and path.startswith(tuple(roots)) and os.path.isfile(path):
            return True
    return False


MAPPED = re.compile(r"^[0-9a-f]+-[0-9a-f]+ \S+ \S+ \S+ [1-9][0-9]* +(/.*)$")
FILES_SECONDS = 60
_files = {}             # {pids: (time, kB)}


def users_of_files():
    """{file: pids that map it}. What belongs to other users of this machine cannot be read."""
    out = {}
    for entry in os.listdir("/proc"):
        if entry.isdigit():
            try:
                with open("/proc/%s/maps" % entry, encoding="utf-8", errors="replace") as f:
                    found = {m.group(1) for m in map(MAPPED.match, f) if m}
            except OSError:
                continue
            for path in found:
                out.setdefault(path, set()).add(int(entry))
    return out


def own_files(tree, users):
    """kB in memory of the files (programs, libraries) that only these processes use."""
    total = 0
    for pid in tree:
        path, found = None, {}          # {file: {name of the line: kB}}
        try:
            with open("/proc/%d/smaps" % pid, encoding="utf-8", errors="replace") as f:
                for line in f:
                    if line[0] in "0123456789abcdef":
                        m = MAPPED.match(line)
                        path = m.group(1) if m and users.get(m.group(1), set()) <= tree else None
                    elif path and line.startswith(("Pss:", "Shared_", "Private_", "Anonymous:")):
                        name, _, rest = line.partition(":")
                        kb = found.setdefault(path, {})
                        kb[name] = kb.get(name, 0) + int(rest.split()[0])
        except (OSError, ValueError):
            continue
        for path, kb in found.items():
            own = kb.get("Anonymous", 0)        # written by the program: already in its own memory
            if len(users.get(path, ())) > 1:
                total += max(0, kb.get("Pss", 0) - own)
            elif not kb.get("Shared_Clean") and not kb.get("Shared_Dirty"):     # else it is shared with a process that cannot be read
                total += max(0, kb.get("Private_Clean", 0) + kb.get("Private_Dirty", 0) - own)
    return total


def plugin_ram(item, procs, children, users):
    """(ramKb, ramTreeKb), or (None, None) if nothing of it runs. ramKb: the memory of the programs of the plugin alone. ramTreeKb: what
    would be free without it: that, the memory of what they launched, and the files that nobody else uses. Python and the libraries of
    the system serve everybody: not counted."""
    folder = item["path"]
    roots = {folder.rstrip("/") + "/", os.path.realpath(folder) + "/"}
    marker = "oc-plugin:%s:" % item["id"]
    mine = {pid for pid, p in procs.items() if any(a.startswith(tuple(roots)) for a in p[2])}
    tree, queue = set(), list(mine | {pid for pid, p in procs.items() if any(a.startswith(marker) for a in p[2])})
    while queue:
        pid = queue.pop()
        if pid not in tree:
            tree.add(pid)
            queue += children.get(pid, [])
    mine |= {pid for pid in tree - mine if runs_from(pid, procs[pid][2], roots)}
    alone = [pid for pid in mine if procs[pid][1] not in SHELLS]
    if not alone:
        return None, None
    key, now = tuple(sorted(tree)), time.monotonic()
    if key not in _files or now - _files[key][0] > FILES_SECONDS:
        if not users:
            users.update(users_of_files())
        _files[key] = (now, own_files(tree, users))
    return sum(procs[pid][3] for pid in alone), sum(procs[pid][3] for pid in tree) + _files[key][1]


def refresh_ram(items):
    procs, users = processes(), {}
    children = {}
    for pid, p in procs.items():
        children.setdefault(p[0], []).append(pid)
    for it in items:
        it["ramKb"], it["ramTreeKb"] = plugin_ram(it, procs, children, users) if it.get("kind") == "plugin" and it.get("path") else (None, None)
    for key in [k for k in _files if not all(pid in procs for pid in k)]:
        del _files[key]


def refresh_services(items):
    """Service state and RAM change from second to second, so they are read fresh on every call, cache or not."""
    refresh_ram(items)
    disabled_ids = set(_state_json().get("disabled", []))
    for it in items:
        names = it.get("service_names") or []
        dis = it.get("id") in disabled_ids
        it["disabled"] = dis
        it["services"] = [dict(zip(("name", "state", "detail"), (n,) + (("disabled", "") if dis else item_status(it["id"], n))))
                          for n in names]
    return items


def plugin_items():
    items = []
    if not PLUGINS_DIR.is_dir():
        return items
    for folder in sorted(PLUGINS_DIR.iterdir(), key=lambda p: p.name.lower()):
        if folder.name.startswith(".") or not (folder / MANIFEST).is_file():
            continue
        try:
            m = json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
            if not isinstance(m, dict):
                continue
        except (OSError, ValueError):
            continue
        pid = m.get("id") if isinstance(m.get("id"), str) and m.get("id") else folder.name
        item = {"id": pid, "name": m.get("name") or pid, "kind": "plugin", "installed": True,
                "highlight": pid in ESSENTIAL, "description": m.get("description", ""),
                "author": m.get("author", ""), "version": m.get("version"), "path": str(folder),
                "open_link": open_link(m), "switches": switches(m), "repository": m.get("repo") or m.get("homepage"),
                "branch": None, "local_commit": None, "dirty": False, "git": False}
        for k in REMOTE_KEYS:
            item.setdefault(k, None)
        g = git_item(folder)
        if g:
            item.update(g, git=True)
            if g["origin"]:
                item["repository"] = g["origin"]
        item["service_names"] = [st["name"] for st in (m.get("startup") if isinstance(m.get("startup"), list) else [])
                                 if isinstance(st, dict) and isinstance(st.get("name"), str)
                                 and st.get("type", "service") == "service"]   # "once" items exit by design
        items.append(item)
    order = {MDNS_ID: 0}
    items.sort(key=lambda p: (order.get(p["id"], 1), str(p["name"]).lower()))
    return items


def check_remote(item):
    if item.get("official"):
        return
    repo = github_repository(item.get("repository") or "")
    if not repo:
        item.update(remote_reachable=None, no_repo=True, error=None)
        return
    if item["git"] and item.get("branch") and item.get("local_commit"):
        item.update(check_git(item["path"], item["branch"], item["local_commit"]))
    elif item["kind"] == "plugin":
        item.update(check_version(repo[0], repo[1], item.get("version")))
    else:   # manager installed without its git folder: offer a reinstall
        item.update(remote_reachable=True, updates_available=None, error=None)


def folder_stamp():
    """Changes when a plugin is installed, updated or removed, from a shell too."""
    try:
        return sorted((f.name, (f / MANIFEST).stat().st_mtime_ns) for f in PLUGINS_DIR.iterdir()
                      if not f.name.startswith(".") and (f / MANIFEST).is_file())
    except OSError:
        return None


def catalog_entries(path):
    """The plugins of a catalog file ({"plugins": [...]}), without what is not usable."""
    try:
        entries = json.loads(path.read_text(encoding="utf-8"))["plugins"]
        return [e for e in entries if isinstance(e, dict) and all(isinstance(e.get(k), str) and e[k] for k in ("id", "url"))]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def same_repo(a, b):
    return a.strip().rstrip("/").removesuffix(".git").lower() == b.strip().rstrip("/").removesuffix(".git").lower()


def source_of(entry, mine=None):
    """Where a plugin is listed: "official" or "unofficial" in OpenCreator's catalog, else "own" (our list), else ""."""
    return ("official" if entry.get("official") is True else "unofficial") if entry else "own" if mine else ""


def find_entry(entries, pid, url):
    return next((e for e in entries if e["id"] == pid or same_repo(e["url"], url or "")), None)


def mark_sources(items):
    catalog, ours = catalog_entries(PLUGINS_DIR / ".catalog.json"), catalog_entries(MY_PLUGINS)
    for p in items:
        if p["kind"] == "plugin":
            entry, mine = (find_entry(entries, p["id"], p.get("repository")) for entries in (catalog, ours))
            p["source"] = source_of(entry, mine)
            p["author"] = (entry or mine or {}).get("author") or p.get("author") or ""


def available_plugins(items):
    """The plugins of my_tunneled_plugins.json that are not installed here. One that is also in OpenCreator's catalog
    (the copy oc-plugin keeps), by ID or by repository, is shown as it is there."""
    catalog = catalog_entries(PLUGINS_DIR / ".catalog.json")
    here = {p["id"] for p in items}
    out = []
    for mine in catalog_entries(MY_PLUGINS):
        entry = find_entry(catalog, mine["id"], mine["url"])
        e = entry or mine
        if e["id"] in here or mine["id"] in here or not URL_RE.match(e["url"]):
            continue
        out.append({"id": e["id"], "name": e.get("name") or e["id"], "kind": "plugin", "installed": False,
                    "description": e.get("description", ""), "author": e.get("author", ""), "note": e.get("note", ""),
                    "repository": e["url"], "source": source_of(entry, mine)})
    return out


def collect_plugins(force=False, remote=False):
    """What is installed is in "plugins", as always (the installers and the API Server read it); the others in "available"."""
    data = installed_plugins(force, remote)
    mark_sources(data["plugins"])
    return {**data, "available": available_plugins(data["plugins"]), "printer_linked": bool(oc_net.linked())}


def installed_plugins(force=False, remote=False):
    now = time.time()
    stamp = folder_stamp()
    with _lock:
        if not force and not remote and _cache["plugins"] is not None and _cache["stamp"] == stamp and now - _cache["time"] < CACHE_SECONDS:
            for item in _cache["plugins"]:
                for one in item.get("switches") or ():
                    one["on"] = is_on(one["key"])
            return {"plugins": refresh_services(_cache["plugins"]), "cached": True, "user": current_user(),
                    "oc_plugin": oc_plugin_bin() is not None}
        previous = {p["id"]: p for p in (_cache["plugins"] or [])}
        items = [pm_item()] + plugin_items()
        for it in items:
            if remote:
                check_remote(it)
            else:
                old = previous.get(it["id"], {})
                if old.get("local_commit") == it.get("local_commit") and old.get("version") == it.get("version"):
                    for k in REMOTE_KEYS:
                        if k in old:
                            it[k] = old[k]
        refresh_services(items)
        _cache.update(time=now, plugins=items, stamp=stamp)
        return {"plugins": items, "cached": False, "user": current_user(),
                "oc_plugin": oc_plugin_bin() is not None}


def discover_local_plugin_links(root=None):
    """open_link of every plugin in ~/printer_data/plugins (for the link bar)."""
    root = Path(root) if root is not None else PLUGINS_DIR
    if not root.is_dir():
        return []
    manifests = []
    if (root / MANIFEST).is_file():
        manifests.append(root / MANIFEST)
    try:
        manifests.extend(f / MANIFEST for f in sorted(root.iterdir(), key=lambda p: p.name.lower())
                         if f.is_dir() and not f.name.startswith(".") and (f / MANIFEST).is_file())
    except OSError:
        return []
    links, seen = [], set()
    for path in manifests:
        try:
            m = json.loads(path.read_text(encoding="utf-8"))
            link = open_link(m)
            if not link:
                continue
            pid = m.get("id") if isinstance(m.get("id"), str) and m.get("id").strip() else path.parent.name
            name = m.get("name") if isinstance(m.get("name"), str) and m.get("name").strip() else pid
            if pid.strip() in seen:
                continue
            seen.add(pid.strip())
            links.append({"id": pid.strip(), "name": name.strip(), "open_link": link, "source": "local"})
        except (OSError, ValueError, TypeError, AttributeError):
            continue
    return links


# ---- password ------------------------------------------------------------------------

UNIX_CHKPWD = next((p for p in ("/usr/sbin/unix_chkpwd", "/sbin/unix_chkpwd") if os.path.exists(p)), None)
_auth_lock = threading.Lock()
_failures = []


def current_user():
    return pwd.getpwuid(os.getuid()).pw_name


def check_user(user):
    """The jobs run as the monitor's own user, with its sudo: another one cannot be used."""
    if user in (None, "", current_user()):
        return None
    return "The Mode Monitor runs as user %s on the SBC: use that one" % current_user()


def check_password(password):
    """None if it is the password of the user running the monitor, else the error."""
    if not isinstance(password, str) or not password or "\n" in password or "\0" in password:
        return "Password required"
    if UNIX_CHKPWD is None:
        return "Cannot verify passwords on this system (unix_chkpwd missing)"
    with _auth_lock:
        now = time.time()
        _failures[:] = [t for t in _failures if now - t < 60]
        if len(_failures) >= 5:
            return "Too many wrong passwords: wait one minute"
        try:
            # unix_chkpwd, not sudo: with NOPASSWD sudo would accept any password.
            r = subprocess.run([UNIX_CHKPWD, current_user(), "nullok"], input=password.encode("utf-8") + b"\0",
                               capture_output=True, timeout=15)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return "Password check failed: %s" % exc
        if r.returncode != 0:
            _failures.append(now)
            time.sleep(1)
            return "Wrong password for user %s" % current_user()
    return None


# ---- jobs (install / update) -------------------------------------------------------------

JOB_UNIT = "oc-plugin-job"
JOB_DIR = Path.home() / ".cache" / JOB_UNIT
RAM_DIR = "/dev/shm"


def moonraker_get(path):
    with urlopen("http://127.0.0.1:7125" + path, timeout=5) as r:
        return json.loads(r.read().decode("utf-8"))["result"]


def print_state():
    try:
        if moonraker_get("/server/info").get("klippy_state") != "ready":
            return "idle"
        status = moonraker_get("/printer/objects/query?print_stats&pause_resume&idle_timeout&manual_probe")["status"]
        if status["print_stats"]["state"] in ("printing", "paused") or (status.get("pause_resume") or {}).get("is_paused"):
            return "busy"
        # "Printing" also while Klipper runs any G-code (homing, calibrations, macros...);
        # manual_probe is waiting for the user in a Z calibration
        if (status.get("idle_timeout") or {}).get("state") == "Printing" or (status.get("manual_probe") or {}).get("is_active"):
            return "working"
        return "idle"
    except (OSError, ValueError, KeyError, TypeError):
        return "unknown"


def job_running():
    try:
        return subprocess.run(["systemctl", "is-active", JOB_UNIT + ".service"], capture_output=True,
                              text=True, timeout=10).stdout.strip() in ("active", "activating", "deactivating")
    except (OSError, subprocess.TimeoutExpired):
        return False


URL_RE = re.compile(r"^https://[A-Za-z0-9.-]+/[A-Za-z0-9._~/-]+$")


def job_script(action, target):
    """Shell commands of a job, or (None, error)."""
    q = shlex.quote
    ocp = "oc-plugin"
    if action in ("pm-install", "pm-update"):
        if official_manager():
            return None, "This oc-plugin is OpenCreator's own: it updates with opencreator-updater"
        cart = TUNNEL_DIR / "pi" / "plugin-manager" / "install.sh"
        if action == "pm-install" and oc_plugin_bin() is None and cart.is_file():
            keep = "export OC_PLUGINS_DIR=%s\n" % q(str(PLUGINS_DIR)) if plugin_items() else ""
            return "set -e\n%secho '>>> OpenCreator plugin manager'; sh %s\n" % (keep, q(str(cart))), None
        d = q(str(PM_DIR))
        return ("set -e\n"
                "if [ -d %(d)s/.git ]; then\n"
                "  echo '>>> git pull'; git -C %(d)s pull --ff-only\n"
                "else\n"
                "  if [ -e %(d)s ]; then mv %(d)s %(d)s.old-$(date +%%Y%%m%%d-%%H%%M%%S); fi\n"
                "  echo '>>> git clone %(url)s'; git clone %(url)s %(d)s\n"
                "fi\n"
                "echo '>>> install.sh'; sh %(d)s/install.sh\n") % {"d": d, "url": q(PM_URL)}, None
    if action == "add-printer":         # over SSH: it asks address and login of the printer in the terminal of the job
        if oc_net.linked():
            return None, "A printer is already linked (oc-plugin link)"
        return "echo '$ add-printer.sh'\nsh %s\n" % q(str(Path(__file__).resolve().parent.parent / "scripts" / "add-printer.sh")), None
    if oc_plugin_bin() is None:
        return None, "oc-plugin is not installed: install the OC plugin manager for SBC first"
    if action == "install-url":
        if not isinstance(target, str) or not URL_RE.match(target.strip()) or ".." in target:
            return None, "Use a git URL like https://github.com/user/plugin"
        return "set -e\necho '>>> oc-plugin install %s'\n%s install %s\n" % (target.strip(), ocp, q(target.strip())), None
    plugin = next((p for p in collect_plugins()["plugins"] if p["kind"] == "plugin" and p["id"] == target), None)
    if plugin is None:
        return None, "Unknown plugin"
    if action == "update":
        return "set -e\necho '>>> oc-plugin update %s'\n%s update %s\n" % (plugin["id"], ocp, q(plugin["id"])), None
    if action in ("remove", "remove-all") and plugin["id"] in ESSENTIAL:
        return None, "%s is needed by the other plugins: it cannot be removed from here" % plugin["name"]
    if action in ("remove", "remove-all"):
        keep = " --keep-data" if action == "remove" else ""
        return "set -e\necho '>>> oc-plugin remove %s%s'\n%s remove %s%s\n" % (
            plugin["id"], keep, ocp, q(plugin["id"]), keep), None
    if action == "force-update":
        return ("set -e\necho '>>> discarding local changes in %(p)s'\n"
                "git -C %(path)s checkout -- .\n"
                "echo '>>> oc-plugin update %(p)s'\n%(ocp)s update %(id)s\n") % {
                    "p": plugin["id"], "path": q(plugin["path"]), "ocp": ocp, "id": q(plugin["id"])}, None
    return None, "Unknown action"


def start_job(action, target, password, force=False):
    """Run an action in its own systemd unit, as the monitor's user, with sudo through askpass."""
    if not _job_lock.acquire(blocking=False):
        return {"success": False, "error": "Another operation is running"}
    secret = None
    try:
        if job_running():
            return {"success": False, "error": "An operation is already running"}
        script, err = job_script(action, target)
        if err:
            return {"success": False, "error": err}
        state = print_state()
        if state == "busy":
            return {"success": False, "error": "Print in progress or paused: blocked (Klipper/Moonraker may restart)"}
        if state == "working":
            return {"success": False, "error": "Klipper is busy (calibration, homing or a macro): try again when it is idle"}
        if state == "unknown" and not force:
            return {"success": False, "need_force": True, "error": "Cannot read the print state"}

        JOB_DIR.mkdir(parents=True, exist_ok=True)
        os.chmod(JOB_DIR, 0o700)
        log_file, rc_file = JOB_DIR / "job.log", JOB_DIR / "job.rc"
        for old in (log_file, rc_file):
            if old.exists():
                old.unlink()
        handle, secret = tempfile.mkstemp(prefix="oc-", dir=RAM_DIR)
        with os.fdopen(handle, "w") as f:
            f.write(password + "\n")
        askpass = JOB_DIR / "askpass.sh"
        askpass.write_text("#!/bin/sh\ncat %s\n" % shlex.quote(secret))
        os.chmod(askpass, 0o700)
        (JOB_DIR / "commands.sh").write_text(
            # sudo once with the Dashboard password: the other sudo calls in this
            # terminal reuse it; questions of the scripts are answered in the terminal
            "sudo -A -v 2>/dev/null || true\n" + script)
        fifo = JOB_DIR / "input"
        if fifo.exists():
            fifo.unlink()
        os.mkfifo(fifo, 0o600)
        runner = JOB_DIR / "run.sh"
        runner.write_text(make_runner(secret, askpass, JOB_DIR / "commands.sh", fifo, log_file, rc_file))
        job = secrets.token_hex(16)
        (JOB_DIR / "job").write_text(job)
        user = pwd.getpwuid(os.getuid())
        started = subprocess.run(
            ["sudo", "-k", "-S", "-p", "", "systemd-run", "--unit=" + JOB_UNIT, "--collect",
             "--uid=%d" % user.pw_uid, "--gid=%d" % user.pw_gid,
             "--setenv=HOME=" + user.pw_dir, "--setenv=USER=" + user.pw_name,
             "--property=RuntimeMaxSec=900", "/bin/sh", str(runner)],
            input=password + "\n", capture_output=True, text=True, timeout=30)
        if started.returncode != 0:
            return {"success": False, "error": "Cannot start (is %s allowed to use sudo?): %s"
                    % (user.pw_name, started.stderr.strip()[-500:])}
        secret = None      # run.sh removes it
        with _lock:
            _cache["plugins"] = None
        return {"success": True, "job": job}
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"success": False, "error": str(exc)}
    finally:
        if secret and os.path.exists(secret):
            os.unlink(secret)
        _job_lock.release()


SCRIPT_BIN = next((p for p in ("/usr/bin/script", "/bin/script") if os.path.exists(p)), None)


def make_runner(secret, askpass, commands, fifo, log_file, rc_file):
    """Shell of a job: the commands run in a pseudo-terminal (util-linux script), so
    install scripts can ask questions and ssh/sudo prompts work; the Dashboard types the
    answers into the FIFO. Without script(1), the commands run without a terminal."""
    q = lambda p: shlex.quote(str(p))
    head = ("#!/bin/sh\n"
            "trap 'rm -f %s' EXIT\n"
            "trap 'exit 1' HUP INT TERM\n"
            # without a terminal sudo uses SUDO_ASKPASS only if DISPLAY is set
            "export SUDO_ASKPASS=%s\n"
            "export DISPLAY=\"${DISPLAY:-:0}\"\n"
            "export PATH=\"/usr/local/bin:$PATH\" TERM=dumb\n"
            # as in scripts/start.sh: this runs outside of it
            "export RES_OPTIONS=\"single-request-reopen timeout:2 attempts:5\"\n"
            "cd \"$HOME\" || exit 1\n") % (q(secret), q(askpass))
    if SCRIPT_BIN:
        # stdin opened read-write: the FIFO never reaches EOF while the job runs
        body = "%s -qfec %s /dev/null <>%s >%s 2>&1\n" % (
            SCRIPT_BIN, q("/bin/sh " + str(commands)), q(fifo), q(log_file))
    else:
        body = "/bin/sh %s </dev/null >%s 2>&1\n" % (q(commands), q(log_file))
    return head + body + "echo $? >%s\n" % q(rc_file)


def job_input(job, text):
    """Types a line (or Ctrl+C) into the terminal of the running job."""
    try:
        if not job or not secrets.compare_digest(job, (JOB_DIR / "job").read_text()):
            return {"success": False, "error": "Unknown job"}
        if not isinstance(text, str) or len(text) > 1000 or "\0" in text:
            return {"success": False, "error": "Invalid input"}
        fifo = JOB_DIR / "input"
        fd = os.open(fifo, os.O_WRONLY | os.O_NONBLOCK)
        try:
            os.write(fd, (text if text == "\x03" else text + "\n").encode("utf-8"))
        finally:
            os.close(fd)
        return {"success": True}
    except (OSError, TypeError, ValueError) as exc:
        return {"success": False, "error": "The job is not waiting for input (%s)" % exc}


def job_status(job):
    """Log and result of the last job, only for who started it."""
    try:
        if not job or not secrets.compare_digest(job, (JOB_DIR / "job").read_text()):
            return {"success": False, "error": "Unknown job"}
        log_file, rc_file = JOB_DIR / "job.log", JOB_DIR / "job.rc"
        running = not rc_file.exists() and job_running()
        text = log_file.read_bytes()[-40000:].decode("utf-8", "replace") if log_file.exists() else ""
        code = None
        if rc_file.exists():
            v = rc_file.read_text().strip()
            code = int(v) if v.isdigit() else None
        if not running:
            with _lock:
                _cache["plugins"] = None
        return {"success": True, "running": running, "exit_code": code, "log": text, "terminal": bool(SCRIPT_BIN)}
    except (OSError, TypeError, ValueError) as exc:
        return {"success": False, "error": str(exc)}

#!/usr/bin/env python3
import json
import os
import pwd
import re
import secrets
import shlex
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlparse
from urllib.request import Request, urlopen

CONFIG_ROOT = Path.home() / "printer_data" / "config"
MANIFEST = "oc_tunneled_component"
CACHE_SECONDS = 600
APP_DIR = Path(__file__).resolve().parent.parent
IGNORE_PYCACHE = ":(exclude,glob)**/__pycache__/**"
_update_lock = threading.Lock()

_cache = {"time": 0, "projects": None}
_lock = threading.Lock()


def git(path, *args):
    try:
        result = subprocess.run(
            ["git", "-C", str(path), *args],
            capture_output=True, text=True, timeout=5
        )
        return result.stdout.strip() if result.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def github_repository(url):
    try:
        parsed = urlparse(url)
        if parsed.hostname not in ("github.com", "www.github.com"):
            return None

        parts = parsed.path.strip("/").removesuffix(".git").split("/")
        if len(parts) != 2 or not all(parts):
            return None

        return parts[0], parts[1]
    except (TypeError, ValueError):
        return None


def github_api(path):
    request = Request(
        "https://api.github.com" + path,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "OpenCreator-Dashboard"
        }
    )
    with urlopen(request, timeout=8) as response:
        return json.loads(response.read().decode("utf-8"))


def check_github(owner, repo, branch, local_commit):
    base = f"/repos/{quote(owner)}/{quote(repo)}"

    try:
        remote = github_api(
            f"{base}/commits/{quote(branch, safe='')}"
        )
        remote_commit = remote["sha"]

        result = {
            "remote_reachable": True,
            "remote_commit": remote_commit,
            "remote_message": remote.get("commit", {}).get(
                "message", ""
            ).splitlines()[0],
            "updates_available": 0,
            "local_ahead": 0,
            "error": None
        }

        if remote_commit == local_commit:
            return result

        comparison = github_api(
            f"{base}/compare/{local_commit}...{remote_commit}"
        )

        result["updates_available"] = comparison.get("ahead_by", 0)
        result["local_ahead"] = comparison.get("behind_by", 0)
        result["comparison_status"] = comparison.get("status")
        return result

    except (HTTPError, URLError, TimeoutError, OSError,
            ValueError, KeyError) as exc:
        return {
            "remote_reachable": False,
            "remote_commit": None,
            "updates_available": None,
            "local_ahead": None,
            "error": str(exc)
        }


def discover_projects(check_remote=False, previous_projects=None):
    projects = []
    previous_by_id = {
        item.get("id"): item
        for item in (previous_projects or [])
        if isinstance(item, dict) and item.get("id")
    }
    ignored = {
        ".git", "__pycache__", ".venv", "venv",
        ".opencreator-updater"
    }

    for current, dirs, files in os.walk(CONFIG_ROOT):
        dirs[:] = [d for d in dirs if d not in ignored]

        if MANIFEST not in files:
            continue

        folder = Path(current)

        try:
            manifest = json.loads(
                (folder / MANIFEST).read_text(encoding="utf-8")
            )

            if manifest.get("schema") != 1:
                continue

            repo_root = git(folder, "rev-parse", "--show-toplevel")
            if not repo_root or Path(repo_root).resolve() != folder.resolve():
                continue

            repository_url = manifest.get("repository", "")
            repository = github_repository(repository_url)

            branch = git(folder, "branch", "--show-current")
            local_commit = git(folder, "rev-parse", "HEAD")
            dirty = bool(git(
                folder, "status", "--porcelain",
                "--untracked-files=normal", "--", ".", IGNORE_PYCACHE
            ))

            item = {
                "id": manifest.get("id"),
                "name": manifest.get("name"),
                "description": manifest.get("description", ""),
                "author": manifest.get("author", ""),
                "repository": repository_url,
                "components": manifest.get("components", []),
                "branch": branch,
                "local_commit": local_commit,
                "dirty": dirty,
                "path": str(folder),
                "install": install_script(folder, manifest),
                "open_link": open_link(manifest),
                "remote_reachable": False,
                "remote_commit": None,
                "updates_available": None,
                "local_ahead": None,
                "error": None
            }

            if (
                item["id"] and item["name"]
                and repository and branch and local_commit
            ):
                if check_remote:
                    owner, repo = repository
                    item.update(
                        check_github(owner, repo, branch, local_commit)
                    )
                else:
                    previous = previous_by_id.get(item["id"], {})
                    for key in (
                        "remote_reachable", "remote_commit",
                        "remote_message", "updates_available",
                        "local_ahead", "comparison_status", "error"
                    ):
                        if key in previous:
                            item[key] = previous[key]

            projects.append(item)

        except (OSError, ValueError, TypeError):
            continue

    return projects


def collect_custom_projects(force=False, check_remote=False):
    now = time.time()

    with _lock:
        if (
            not force
            and not check_remote
            and _cache["projects"] is not None
            and now - _cache["time"] < CACHE_SECONDS
        ):
            return {"projects": _cache["projects"], "cached": True}

        previous_projects = _cache["projects"] or []
        projects = discover_projects(
            check_remote=check_remote,
            previous_projects=previous_projects,
        )
        _cache["time"] = now
        _cache["projects"] = projects

        return {"projects": projects, "cached": False}


def run_git(path, *args):
    result = subprocess.run(
        ["git", "-C", str(path), *args], capture_output=True, text=True,
        timeout=60, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "git %s failed" % args[0])
    return result.stdout.strip()


def python_error(path):
    """First syntax error in the Python files of a project, or None."""
    for file in Path(path).rglob("*.py"):
        try:
            compile(file.read_bytes(), str(file), "exec")
        except (SyntaxError, ValueError) as exc:
            return "%s: %s" % (file.name, exc)
    return None


def restart_services(path):
    """Restart the services listed in the manifest ("services": [...]).

    Needs a NOPASSWD sudo rule for each one. Returns those not restarted.
    """
    try:
        manifest = json.loads((path / MANIFEST).read_text(encoding="utf-8"))
        services = list(manifest.get("services", []))
    except (OSError, ValueError, TypeError, AttributeError):
        return []

    failed = []
    for name in services:
        # Klipper is never restarted from here: a print may be running.
        if (not isinstance(name, str) or name == "klipper.service"
                or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.@-]*\.service",
                                    name)):
            failed.append(str(name))
            continue
        try:
            done = subprocess.run(
                ["sudo", "-n", "/usr/bin/systemctl", "restart",
                 "--no-block", name],
                capture_output=True, timeout=15
            ).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            done = False
        if not done:
            failed.append(name)
    return failed


def update_project(project_id, force=False):
    """Update one project from GitHub. Force mode discards tracked local changes."""
    if not _update_lock.acquire(blocking=False):
        return {"success": False, "error": "Another update is running"}

    try:
        project = next((p for p in collect_custom_projects()["projects"]
                        if p["id"] == project_id), None)
        if project is None or not project.get("branch"):
            return {"success": False, "error": "Unknown project"}

        path = Path(project["path"])
        run_git(path, "fetch", "origin", project["branch"])

        # Compiled files rewritten by Python must not block the update.
        if run_git(path, "ls-files", "--", "*.pyc"):
            run_git(path, "checkout", "--", "*.pyc")

        if (
            not force
            and run_git(path, "status", "--porcelain", "--untracked-files=no",
                        "--", ".", IGNORE_PYCACHE)
        ):
            return {"success": False,
                    "error": "Local changes present: update refused"}

        old = run_git(path, "rev-parse", "HEAD")
        local_changed = []
        if force:
            local_changed = (
                run_git(path, "diff", "--name-only").splitlines()
                + run_git(path, "diff", "--cached", "--name-only").splitlines()
            )
            run_git(path, "reset", "--hard", "FETCH_HEAD")
        else:
            run_git(path, "merge", "--ff-only", "FETCH_HEAD")

        changed = sorted(set(
            local_changed
            + run_git(path, "diff", "--name-only", old, "HEAD").splitlines()
        ))

        error = python_error(path)
        if error:
            run_git(path, "reset", "--hard" if force else "--keep", old)
            return {"success": False,
                    "error": "Broken update, rolled back. " + error}

        with _lock:
            _cache["projects"] = None

        return {
            "success": True,
            "restart_failed": restart_services(path) if changed else [],
            "restart": bool(changed) and path.resolve() == APP_DIR,
            "install_needed": any(
                name.endswith("install.sh") for name in changed
            ),
        }

    except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        return {"success": False, "error": str(exc)}

    finally:
        _update_lock.release()


# ---------------------------------------------------------------------------
# Password protected actions. The password is never stored: for an install it
# stays in a RAM file (readable only by this user) until the script ends.
# ---------------------------------------------------------------------------

UNIX_CHKPWD = next(
    (p for p in ("/usr/sbin/unix_chkpwd", "/sbin/unix_chkpwd") if os.path.exists(p)),
    None
)
INSTALL_UNIT = "oc-project-install"
JOB_DIR = Path.home() / ".cache" / INSTALL_UNIT
RAM_DIR = "/dev/shm"
_auth_lock = threading.Lock()
_failures = []


def current_user():
    return pwd.getpwuid(os.getuid()).pw_name


def check_password(password):
    """None if the password of this user is right, otherwise the error text."""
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
            # unix_chkpwd, not sudo: with NOPASSWD sudo accepts any password.
            result = subprocess.run(
                [UNIX_CHKPWD, current_user(), "nullok"],
                input=password.encode("utf-8") + b"\0",
                capture_output=True, timeout=15
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return "Password check failed: %s" % exc
        if result.returncode != 0:
            _failures.append(now)
            time.sleep(1)
            return "Wrong password"
    return None


def open_link(manifest):
    """The optional "open_link" of the manifest: an http(s) address the
    dashboard opens in a new tab, or None."""
    link = manifest.get("open_link")
    if isinstance(link, str) and re.fullmatch(r"https?://[^\s<>\"']+", link.strip()):
        return link.strip()
    return None


def discover_local_plugin_links(root=None):
    """Read opencreator-plugin.json files from ~/printer_data/plugins.

    The root may contain plugin folders, or a manifest directly. No Git
    metadata is required: these are installed local plugin directories.
    """
    root = Path(root) if root is not None else (
        Path.home() / "printer_data" / "plugins"
    )
    if not root.is_dir():
        return []

    manifests = []
    direct_manifest = root / "opencreator-plugin.json"
    if direct_manifest.is_file():
        manifests.append(direct_manifest)

    try:
        manifests.extend(
            folder / "opencreator-plugin.json"
            for folder in sorted(root.iterdir(), key=lambda item: item.name.lower())
            if folder.is_dir() and not folder.name.startswith(".")
            and (folder / "opencreator-plugin.json").is_file()
        )
    except OSError:
        return []

    links = []
    seen = set()
    for path in manifests:
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(manifest, dict):
                continue
            link = open_link(manifest)
            if not link:
                continue

            plugin_id = manifest.get("id")
            if not isinstance(plugin_id, str) or not plugin_id.strip():
                plugin_id = path.parent.name
            name = manifest.get("name")
            if not isinstance(name, str) or not name.strip():
                name = plugin_id

            key = plugin_id.strip()
            if key in seen:
                continue
            seen.add(key)
            links.append({
                "id": key,
                "name": name.strip(),
                "open_link": link,
                "source": "local",
            })
        except (OSError, ValueError, TypeError):
            continue

    return links


def install_script(folder, manifest):
    """Name of the install script declared by the project, or None."""
    name = manifest.get("install")
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*\.sh", name):
        return None
    script = folder / name
    if not script.is_file() or script.resolve().parent != folder.resolve():
        return None
    return name


def moonraker_get(path):
    with urlopen("http://127.0.0.1:7125" + path, timeout=5) as response:
        return json.loads(response.read().decode("utf-8"))["result"]


def print_state():
    """"busy", "idle" or "unknown" for the printer driven by this host."""
    try:
        if moonraker_get("/server/info").get("klippy_state") != "ready":
            return "idle"
        status = moonraker_get("/printer/objects/query?print_stats")["status"]
        state = status["print_stats"]["state"]
        return "busy" if state in ("printing", "paused") else "idle"
    except (OSError, ValueError, KeyError, TypeError):
        return "unknown"


def install_running():
    try:
        return subprocess.run(
            ["systemctl", "is-active", INSTALL_UNIT + ".service"],
            capture_output=True, text=True, timeout=10
        ).stdout.strip() in ("active", "activating", "deactivating")
    except (OSError, subprocess.TimeoutExpired):
        return False


def start_install(project_id, password, force=False):
    """Run the project's install script in its own systemd unit.

    A separate unit survives when the script restarts this monitor.
    The caller must have checked the password.
    """
    if not _update_lock.acquire(blocking=False):
        return {"success": False, "error": "Another operation is running"}

    secret = None
    try:
        project = next((p for p in collect_custom_projects()["projects"]
                        if p["id"] == project_id), None)
        if project is None or not project.get("install"):
            return {"success": False, "error": "This project has no install script"}
        if install_running():
            return {"success": False, "error": "An installation is already running"}

        state = print_state()
        if state == "busy":
            return {"success": False, "error": "Print in progress or paused: install blocked"}
        if state == "unknown" and not force:
            return {"success": False, "need_force": True,
                    "error": "Cannot read the print state"}

        folder = Path(project["path"])
        script = folder / project["install"]
        with script.open("rb") as f:
            shell = "bash" if b"bash" in f.readline() else "sh"

        JOB_DIR.mkdir(parents=True, exist_ok=True)
        os.chmod(JOB_DIR, 0o700)
        log_file, rc_file = JOB_DIR / "install.log", JOB_DIR / "install.rc"
        for old in (log_file, rc_file):
            if old.exists():
                old.unlink()

        handle, secret = tempfile.mkstemp(prefix="oc-", dir=RAM_DIR)
        with os.fdopen(handle, "w") as f:
            f.write(password + "\n")

        askpass = JOB_DIR / "askpass.sh"
        askpass.write_text("#!/bin/sh\ncat %s\n" % shlex.quote(secret))
        os.chmod(askpass, 0o700)

        runner = JOB_DIR / "run.sh"
        runner.write_text(
            "#!/bin/sh\n"
            "trap 'rm -f %(secret)s' EXIT\n"
            "trap 'exit 1' HUP INT TERM\n"
            # sudo falls back to askpass without a terminal only if DISPLAY is set
            "export SUDO_ASKPASS=%(askpass)s\n"
            "export DISPLAY=\"${DISPLAY:-:0}\"\n"
            "cd %(folder)s || exit 1\n"
            "%(shell)s %(script)s </dev/null >%(log)s 2>&1\n"
            "echo $? >%(rc)s\n" % {
                "secret": shlex.quote(secret),
                "askpass": shlex.quote(str(askpass)),
                "folder": shlex.quote(str(folder)),
                "shell": shell,
                "script": shlex.quote("./" + project["install"]),
                "log": shlex.quote(str(log_file)),
                "rc": shlex.quote(str(rc_file)),
            }
        )

        job = secrets.token_hex(16)
        (JOB_DIR / "job").write_text(job)

        user = pwd.getpwuid(os.getuid())
        # No terminal here, so sudo inside the script uses SUDO_ASKPASS.
        started = subprocess.run(
            ["sudo", "-k", "-S", "-p", "", "systemd-run",
             "--unit=" + INSTALL_UNIT, "--collect",
             "--uid=%d" % user.pw_uid, "--gid=%d" % user.pw_gid,
             "--setenv=HOME=" + user.pw_dir, "--setenv=USER=" + user.pw_name,
             "--property=RuntimeMaxSec=900",
             "/bin/sh", str(runner)],
            input=password + "\n", capture_output=True, text=True, timeout=30
        )
        if started.returncode != 0:
            return {"success": False,
                    "error": "Cannot start (is this user allowed to use sudo?): "
                             + started.stderr.strip()[-500:]}

        secret = None   # now removed by run.sh
        with _lock:
            _cache["projects"] = None
        return {"success": True, "job": job}

    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"success": False, "error": str(exc)}

    finally:
        if secret and os.path.exists(secret):
            os.unlink(secret)
        _update_lock.release()


def install_status(job):
    """Log and result of the last installation, only for who started it."""
    try:
        if not job or not secrets.compare_digest(job, (JOB_DIR / "job").read_text()):
            return {"success": False, "error": "Unknown job"}
        log_file, rc_file = JOB_DIR / "install.log", JOB_DIR / "install.rc"
        running = not rc_file.exists() and install_running()
        text = ""
        if log_file.exists():
            text = log_file.read_bytes()[-20000:].decode("utf-8", "replace")
        code = None
        if rc_file.exists():
            value = rc_file.read_text().strip()
            code = int(value) if value.isdigit() else None
        return {"success": True, "running": running, "exit_code": code, "log": text}
    except (OSError, TypeError, ValueError) as exc:
        return {"success": False, "error": str(exc)}

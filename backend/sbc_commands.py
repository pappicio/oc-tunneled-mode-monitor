"""OpenCreator commands that belong to this machine in tunneled mode: Klipper and its logs are here, not on the Creator."""
import json
import os
import platform
import re
import subprocess
import tempfile
import threading
import time
import zipfile
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

MOONRAKER = "http://127.0.0.1:7125"
RESTART = ["/usr/bin/sudo", "-n", "/usr/bin/systemctl", "restart", "klipper.service"]
LOG_TAIL = 2000000
SECRET = re.compile(r"^([ \t]*[A-Za-z_]*(?:url|password|token|secret|key)[A-Za-z_]*[ \t]*[:=]).*$", re.I | re.M)
LOCK = threading.Lock()

# name: (title, description), in the order of the page
COMMANDS = {
    "restart-klipper.sh": ("Restart Klipper", "Restarts Klipper on the SBC."),
    "support-zip.sh": ("Support zip", "Makes support.zip in the config folder of the SBC (Mainsail > Machine): recent logs, configs "
                                      "without passwords and tokens, system details."),
}


def printer_state():
    """busy, idle or unknown."""
    try:
        with urlopen(f"{MOONRAKER}/printer/objects/query?print_stats", timeout=5) as r:
            state = json.load(r)["result"]["status"]["print_stats"]["state"]
        return "busy" if state in ("printing", "paused") else "idle"
    except HTTPError:
        pass            # Moonraker is up, Klipper does not answer it
    except (URLError, OSError, ValueError, KeyError, TypeError):
        return "unknown"
    try:
        with urlopen(f"{MOONRAKER}/server/info", timeout=5) as r:
            state = json.load(r)["result"]["klippy_state"]
        return "idle" if state in ("error", "shutdown", "disconnected") else "unknown"
    except (URLError, OSError, ValueError, KeyError, TypeError):
        return "unknown"


def restart_klipper():
    try:
        done = subprocess.run(RESTART, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=90)
    except (OSError, subprocess.SubprocessError) as exc:
        return {"success": False, "error": f"Klipper was not restarted: {type(exc).__name__}"}
    if done.returncode:
        return {"success": False, "error": "Klipper was not restarted: " + done.stdout.decode("utf-8", "replace").strip()}
    return {"success": True, "output": "Klipper restarted on the SBC."}


def shell(*command):
    try:
        out = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=20).stdout
        return "$ %s\n%s\n" % (" ".join(command), out.decode("utf-8", "replace"))
    except (OSError, subprocess.SubprocessError) as exc:
        return "$ %s\n%s\n" % (" ".join(command), type(exc).__name__)


def tail(path):
    with open(path, "rb") as f:
        size = f.seek(0, os.SEEK_END)
        f.seek(max(0, size - LOG_TAIL))
        return f.read().decode("utf-8", "replace")


def support_zip():
    data = Path.home() / "printer_data"
    config, target = data / "config", data / "config" / "support.zip"
    files = [("logs/" + p.name, p) for p in sorted((data / "logs").glob("*.log"))]
    files += [("config/" + p.relative_to(config).as_posix(), p) for pattern in ("*.cfg", "moonraker.conf", "AFC/*.cfg")
              for p in sorted(config.glob(pattern))]
    temp, skipped, count = None, [], 0
    try:
        fd, temp = tempfile.mkstemp(prefix=".support-", dir=config)
        with os.fdopen(fd, "wb") as f, zipfile.ZipFile(f, "w", zipfile.ZIP_DEFLATED) as z:
            for name, path in files:
                try:
                    text = tail(path) if name.startswith("logs/") else path.read_text("utf-8", "replace")
                except OSError:
                    skipped.append(name)
                    continue
                z.writestr(name, SECRET.sub(r"\1 <removed>", text))
                count += 1
            z.writestr("system.txt", time.ctime() + "\n" + " ".join(platform.uname()) + "\n"
                       + shell("git", "-C", str(Path.home() / "klipper"), "log", "-1", "--oneline")
                       + shell("df", "-h") + shell("free") + shell("ps", "-eo", "pid,user,pcpu,pmem,comm"))
        os.chmod(temp, 0o644)
        os.replace(temp, target)
        temp = None
    except (OSError, zipfile.BadZipFile) as exc:
        return {"success": False, "error": f"support.zip was not made: {exc}"}
    finally:
        if temp:
            os.unlink(temp)
    note = "\nNot readable, left out: " + ", ".join(skipped) if skipped else ""
    return {"success": True, "output": f"support.zip is ready: {count} files, {target.stat().st_size // 1024 + 1} KB.\n"
                                       "Mainsail > Machine > config > support.zip" + note}


def listing(creator):
    """The Creator's list, with the commands of this machine in the place of its own."""
    commands = creator.get("commands") if isinstance(creator, dict) else None
    commands = [c for c in commands if isinstance(c, dict)] if isinstance(commands, list) else []
    mine = {name: {"name": name, "title": title, "description": text, "usage": "", "known": True, "enabled": True,
                   "available": True, "params": [], "free": None} for name, (title, text) in COMMANDS.items()}
    out = [mine.pop(c.get("name"), c) for c in commands]
    return {"success": True, "commands": out + list(mine.values())}


def run(name, force=False):
    """(HTTP status, answer), with the same words as the API Server."""
    if not LOCK.acquire(blocking=False):
        return 409, {"success": False, "error": "Another command of the SBC is working: try again in a moment"}
    try:
        if name == "support-zip.sh":
            return 200, support_zip()
        state = "idle" if force else printer_state()
        if state == "busy":
            return 409, {"success": False, "error": "The printer is printing: try again when it is idle"}
        if state == "unknown":
            return 200, {"success": False, "need_force": True, "error": "The print state cannot be read"}
        return 200, restart_klipper()
    finally:
        LOCK.release()

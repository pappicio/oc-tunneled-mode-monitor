"""Bridge: canale generico SBC <-> Creator (lato SBC, specchio dell'api-server).

Bacheca (data):  <bridge>/data/<chiave>   chiave = [a-z0-9_-]{1,32}, valore <= 4 KB
  POST   /api/data/<chiave>   body = valore (scrittura atomica)
  GET    /api/data/<chiave>   {"key","value","age_s"}
  DELETE /api/data/<chiave>
  GET    /api/data            elenco chiavi con eta'

Comandi (cmd):   <bridge>/cmd/<nome>   script eseguibile, NON scrivibile da group/other
  POST   /api/cmd/<nome>      body -> stdin, header X-OC-Timeout (1..120 s, default 30)
                              {"success","rc","timeout","stdout","stderr"}
  GET    /api/cmd             elenco comandi

<bridge> = $OC_BRIDGE_DIR oppure ~/printer_data/bridge

Lo stesso modulo fa anche da client verso la Creator (put/get/delete/run_remote),
usato dal monitor e dalla CLI bin/oc-bridge.
"""

import json
import os
import re
import socket
import stat
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

import oc_net

DATA_MAX = 4096
CMD_BODY_MAX = 16384
OUT_MAX = 16384
NAME_RE = re.compile(r"[a-z0-9_-]{1,32}")


def bridge_dir():
    return Path(os.environ.get("OC_BRIDGE_DIR") or Path.home() / "printer_data" / "bridge")


def valid_name(name):
    return isinstance(name, str) and NAME_RE.fullmatch(name) is not None


def _sub(name):
    path = bridge_dir() / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def _err(code, message):
    return code, {"success": False, "error": message}


# ------------------------------------------------------------------ data

INPLACE_MAX = 64


def write_value(path, value):
    """Scrive un valore in modo che Klipper (temperature_host, file aperto una volta
    e riletto col seek) veda sempre l'ultimo dato.

    Valori brevi (<= 64 byte): nello STESSO file, riempito di spazi fino alla
    lunghezza attuale, cosi' non si accorcia mai e chi legge non trova mai un file
    vuoto o a meta'. Valori lunghi: file temporaneo + rename atomico.
    """
    path = Path(path)
    value = value.rstrip(b"\r\n")
    if len(value) <= INPLACE_MAX:
        fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
        try:
            size = os.fstat(fd).st_size
            if size <= INPLACE_MAX + 1:
                want = len(value) + 1
                buf = value + b" " * max(0, size - want) + b"\n"
                if os.pwrite(fd, buf, 0) != len(buf):
                    raise OSError("short write")
                return
        finally:
            os.close(fd)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(value + b"\n")
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def data_put(key, value):
    if not valid_name(key):
        return _err(400, "Invalid key")
    if isinstance(value, str):
        value = value.encode("utf-8")
    if len(value) > DATA_MAX:
        return _err(413, "Value too large")
    try:
        write_value(_sub("data") / key, value)
    except OSError:
        return _err(500, "Write failed")
    return 200, {"success": True, "key": key, "bytes": len(value.rstrip(b"\r\n"))}


def data_get(key):
    if not valid_name(key):
        return _err(400, "Invalid key")
    path = _sub("data") / key
    try:
        st = path.stat()
        raw = path.read_bytes()[:DATA_MAX + 1]
    except FileNotFoundError:
        return _err(404, "Key not found")
    except OSError:
        return _err(500, "Read failed")
    value = raw.decode("utf-8", "replace").rstrip("\r\n ")
    return 200, {"key": key, "value": value, "age_s": int(time.time() - st.st_mtime)}


def data_delete(key):
    if not valid_name(key):
        return _err(400, "Invalid key")
    try:
        (_sub("data") / key).unlink()
    except FileNotFoundError:
        pass
    except OSError:
        return _err(500, "Delete failed")
    return 200, {"success": True}


def data_list():
    now = time.time()
    keys = []
    for entry in sorted(_sub("data").iterdir()):
        try:
            st = entry.lstat()
        except OSError:
            continue
        if valid_name(entry.name) and stat.S_ISREG(st.st_mode):
            keys.append({"key": entry.name, "age_s": int(now - st.st_mtime)})
    return 200, {"keys": keys}


# ------------------------------------------------------------------ cmd

def _cmd_ok(st):
    return (stat.S_ISREG(st.st_mode)
            and st.st_mode & stat.S_IXUSR
            and not st.st_mode & (stat.S_IWGRP | stat.S_IWOTH)
            and st.st_uid in (0, os.getuid()))


def cmd_list():
    commands = []
    for entry in sorted(_sub("cmd").iterdir()):
        try:
            if valid_name(entry.name) and _cmd_ok(entry.lstat()):
                commands.append(entry.name)
        except OSError:
            continue
    return 200, {"commands": commands}


def cmd_run(name, body=b"", timeout=30, peer=""):
    if not valid_name(name):
        return _err(400, "Invalid command name")
    path = _sub("cmd") / name
    try:
        st = path.lstat()
    except FileNotFoundError:
        return _err(404, "Command not found")
    if not stat.S_ISREG(st.st_mode) or not st.st_mode & stat.S_IXUSR:
        return _err(404, "Command not found")
    if st.st_mode & (stat.S_IWGRP | stat.S_IWOTH) or st.st_uid not in (0, os.getuid()):
        return _err(403, "Command is writable by others")
    try:
        timeout = int(timeout)
    except (TypeError, ValueError):
        timeout = 30
    timeout = max(1, min(120, timeout))
    env = dict(os.environ, OC_BRIDGE_PEER=peer or "", OC_BRIDGE_DIR=str(bridge_dir()))
    try:
        proc = subprocess.Popen([str(path)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, env=env, cwd=str(path.parent),
                                start_new_session=True)
    except OSError as exc:
        return _err(500, f"Unable to start command: {exc}")
    timed_out = False
    try:
        out, err = proc.communicate(body or b"", timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        try:
            os.killpg(proc.pid, 9)
        except OSError:
            proc.kill()
        out, err = proc.communicate()
    rc = -1 if timed_out else proc.returncode
    if rc is not None and rc < 0 and not timed_out:
        rc = 128 - rc  # ucciso da segnale
    return 200, {
        "success": rc == 0,
        "rc": rc,
        "timeout": timed_out,
        "stdout": out[:OUT_MAX].decode("utf-8", "replace"),
        "stderr": err[:OUT_MAX].decode("utf-8", "replace"),
    }


# ------------------------------------------------------------------ HTTP (server side)

def handle(method, path, headers, read_body, peer):
    """Ritorna (code, dict) se la richiesta e' del bridge, altrimenti None."""
    if method == "GET" and path == "/api/data":
        return data_list()
    if method == "GET" and path == "/api/cmd":
        return cmd_list()
    if path.startswith("/api/data/"):
        key = path[len("/api/data/"):]
        if method == "GET":
            return data_get(key)
        if method == "DELETE":
            return data_delete(key)
        if method == "POST":
            body = read_body(DATA_MAX)
            if body is None:
                return _err(413, "Value too large")
            return data_put(key, body)
        return _err(404, "Endpoint not found")
    if path.startswith("/api/cmd/") and method == "POST":
        body = read_body(CMD_BODY_MAX)
        if body is None:
            return _err(413, "Body too large")
        if path == PAGES_CMD and asks_for_pages(body):
            code, answer = remote_run("oc-happyscreen", body, 8)
            return code or 502, answer
        return cmd_run(path[len("/api/cmd/"):], body, headers.get("X-OC-Timeout", 30), peer)
    return None


# The app for Android may only have the address of this machine: the pages of the touchscreen are on the Creator, and it
# reads them through here. Only the reading: installing one is not passed on.
PAGES_CMD = "/api/cmd/oc-happyscreen"


def asks_for_pages(body):
    try:
        asked = json.loads(body or b"")
    except ValueError:
        return False
    return isinstance(asked, dict) and "pages" in asked and not set(asked) - {"pages", "have"}


# ------------------------------------------------------------------ client verso l'altro lato

CREATOR_IP_MAX_AGE = 300  # il monitor lo rinnova ogni 60 s


def creator_base():
    """http://<IP della Creator>:8765.

    0) l'IP che conosce il link di OpenCreator (oc-plugin link). Altrimenti:
    1) creator_ip in config.json se e' gia' un IP;
    2) l'IP che il mode monitor tiene aggiornato nella bacheca locale (chiave creator_ip);
    3) altrimenti risolve il nome una volta (e se non risolve usa il nome).
    """
    if oc_net.linked():
        return f"http://{oc_net.linked()}:8765"
    config_path = Path(os.environ.get("OC_CONFIG_FILE")
                       or Path.home() / "printer_data" / "config" / "config.json")
    creator = str(json.loads(config_path.read_text(encoding="utf-8"))["creator_ip"]).strip()
    if re.fullmatch(r"[0-9]{1,3}(\.[0-9]{1,3}){3}", creator):
        return f"http://{creator}:8765"
    code, cached = data_get("creator_ip")
    if code == 200 and cached.get("age_s", 1e9) <= CREATOR_IP_MAX_AGE:
        ip = cached.get("value", "").strip()
        if re.fullmatch(r"[0-9]{1,3}(\.[0-9]{1,3}){3}", ip):
            return f"http://{ip}:8765"
    try:
        ip = socket.getaddrinfo(creator, 8765, socket.AF_INET, socket.SOCK_STREAM)[0][4][0]
        return f"http://{ip}:8765"
    except (OSError, IndexError):
        return f"http://{creator}:8765"


def request(base, method, path, body=None, timeout=10, headers=None):
    """Ritorna (code, dict). Errori di rete -> (0, {"success": False, "error": ...})."""
    data = body.encode("utf-8") if isinstance(body, str) else body
    req = urllib.request.Request(base + path, data=data, method=method,
                                 headers=dict(headers or {}, **{"Content-Type": "text/plain"}))
    try:
        with (oc_net.send if path.startswith("/api/cmd/") else urllib.request.urlopen)(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read().decode("utf-8") or "{}")
        except ValueError:
            return exc.code, {"success": False, "error": str(exc)}
    except (OSError, ValueError) as exc:
        return 0, {"success": False, "error": str(exc)}


def remote_put(key, value, base=None, timeout=5):
    return request(base or creator_base(), "POST", f"/api/data/{key}", value, timeout)


def remote_get(key, base=None, timeout=5):
    return request(base or creator_base(), "GET", f"/api/data/{key}", None, timeout)


def remote_delete(key, base=None, timeout=5):
    return request(base or creator_base(), "DELETE", f"/api/data/{key}", None, timeout)


def remote_run(name, body=b"", cmd_timeout=30, base=None):
    return request(base or creator_base(), "POST", f"/api/cmd/{name}", body or b"",
                   timeout=cmd_timeout + 5, headers={"X-OC-Timeout": str(cmd_timeout)})

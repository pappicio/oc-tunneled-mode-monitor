#!/usr/bin/env python3
"""oc_setup.py: the installers complete the other machine without SSH and without a password.
The same file is in api-server (Creator) and oc-tunneled-mode-monitor (SBC): each of the two asks the other.

  oc_setup.py check [HOST]                          exit 0 if the other machine accepts requests, else 1 and why
  oc_setup.py install REPO [--ref BRANCH] [NAME=VALUE...]    installs or updates https://github.com/pappicio/REPO there
  oc_setup.py serve                                 a request on stdin, the answer on stdout (run by the API Server)

It works after "oc-plugin link" (OpenCreator's link between the two), in tunneled and in SoC mode: requests and
answers are signed with the key of that link, over the port 8765 of API Server and Mode Monitor. The key is only read,
and never sent. "oc-plugin link --remove" ends this too. Without the key the installers use SSH, as before.

What can be asked is only this: a plugin of github.com/pappicio, never during a print. If the repository has a
scripts/oc-peer-setup.sh, that runs instead of oc-plugin install (for a plugin whose other half is not the whole repo).
Signed is not encrypted: no passwords or tokens in NAME=VALUE.
"""
import hashlib
import hmac
import json
import os
import re
import secrets
import signal
import subprocess
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))      # this plugin
PLUGINS = os.environ.get("OC_SETUP_PLUGINS") or os.path.dirname(HERE)
SOC = os.path.isdir("/usr/data/opencreator")
ME, PEER = ("printer", "sbc") if SOC else ("sbc", "printer")
OWNER = "https://github.com/pappicio/"
PORT = 8765
WORK = "/tmp/.oc-setup-%d" % os.getuid()
REPO_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,60}$")
REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,60}$")
VALUE_RE = re.compile(r"^[A-Za-z0-9.:_-]{0,64}$")
NAMES = ("OC_CREATOR_IP", "OC_MDNS_CREATOR_IP", "OC_WG_CREATOR_IP", "OC_API_REMOTE_HOST")
LIFE = 60           # seconds a challenge is good for
JOB_TIME = 900
MAX = 64 * 1024


class Refused(Exception):
    pass


# ---- the key ---------------------------------------------------------------------------------------------------
def key():
    try:
        with open(os.path.join(PLUGINS, ".link.json")) as f:
            link = json.load(f)
        value = bytes.fromhex(link["key"])
    except (OSError, ValueError, KeyError, TypeError):
        raise Refused("the two machines are not linked (oc-plugin link)")
    if len(value) < 16 or not link.get("address"):
        raise Refused("the link between the two machines is not complete (oc-plugin link)")
    return value


def sign(secret, *parts):
    mac = hmac.new(secret, digestmod=hashlib.sha256)
    for part in ("oc-setup-1",) + parts:            # never the same text as a request of the link itself
        data = part.encode("utf-8")
        mac.update(b"%d:" % len(data) + data)
    return mac.hexdigest()


# ---- the machine that is asked -----------------------------------------------------------------------------------
def work():
    try:
        os.mkdir(WORK, 0o700)
    except FileExistsError:
        pass
    st = os.lstat(WORK)
    if st.st_uid != os.getuid() or not os.path.isdir(WORK) or os.path.islink(WORK) or st.st_mode & 0o077:
        raise Refused("%s belongs to someone else" % WORK)
    return WORK


def new_challenge():
    folder = work()
    old = sorted((os.path.getmtime(os.path.join(folder, n)), n) for n in os.listdir(folder) if n.startswith("c-"))
    for when, name in old[:-20] + [x for x in old[-20:] if not 0 <= time.time() - x[0] < LIFE]:
        try:
            os.unlink(os.path.join(folder, name))
        except OSError:
            pass
    value = secrets.token_hex(16)
    os.close(os.open(os.path.join(folder, "c-" + value), os.O_CREAT | os.O_EXCL, 0o600))
    return value


def take_challenge(value):
    """True once for each challenge given."""
    if not isinstance(value, str) or not re.match(r"^[0-9a-f]{32}$", value):
        return False
    path = os.path.join(work(), "c-" + value)
    try:
        fresh = 0 <= time.time() - os.path.getmtime(path) < LIFE
        os.unlink(path)
        return fresh
    except OSError:
        return False


def printing():
    try:
        with urllib.request.urlopen("http://127.0.0.1:7125/printer/objects/query?print_stats=state", timeout=4) as r:
            return json.load(r)["result"]["status"]["print_stats"]["state"] in ("printing", "paused")
    except Exception:
        return False            # Klipper is on the other machine now: the one that asks looks there


def can_sudo():
    """On the SBC the scripts use sudo, and nobody is there to type its password."""
    if os.getuid() == 0:
        return True
    try:
        return subprocess.run(["sudo", "-n", "true"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=10).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


JOB = r'''
set -u
T=$(mktemp -d) || exit 1
trap 'rm -rf "$T"' EXIT
O=$(command -v oc-plugin 2>/dev/null) || O=/usr/data/opencreator/plugin-manager/oc-plugin
[ -f "$O" ] || { echo "ERROR: oc-plugin not found"; exit 1; }
if [ -n "$REF" ]; then git clone -q --depth 1 --branch "$REF" "$URL" "$T/plugin"; else git clone -q --depth 1 "$URL" "$T/plugin"; fi ||
    { echo "ERROR: cannot download $URL"; exit 1; }
if [ -f "$T/plugin/scripts/oc-peer-setup.sh" ]; then sh "$T/plugin/scripts/oc-peer-setup.sh"; exit $?; fi
ID=$(sed -n 's/^[[:space:]]*"id"[[:space:]]*:[[:space:]]*"\([a-z0-9_-]*\)".*/\1/p' "$T/plugin/opencreator-plugin.json" | head -n 1)
[ -n "$ID" ] || { echo "ERROR: $URL is not a plugin"; exit 1; }
if [ -d "$PLUGINS/$ID" ]; then sh "$O" update "$ID"
elif [ -n "$REF" ]; then sh "$O" install "$URL" --ref "$REF"
else sh "$O" install "$URL"; fi
'''


def job_path(name):
    return os.path.join(work(), name)


def job_running():
    try:
        with open(job_path("pid")) as f:
            pid = int(f.read())
        os.kill(pid, 0)
        return not os.path.exists(job_path("exit"))
    except (OSError, ValueError):
        return False


def start(asked):
    repo, ref, env = asked.get("repo"), asked.get("ref") or "", asked.get("env") or {}
    if not isinstance(repo, str) or not REPO_RE.match(repo) or ".." in repo:
        raise Refused("only a plugin of %s" % OWNER)
    if not isinstance(ref, str) or (ref and (not REF_RE.match(ref) or ".." in ref)):
        raise Refused("branch name not valid")
    if not isinstance(env, dict) or not all(k in NAMES and isinstance(v, str) and VALUE_RE.match(v) for k, v in env.items()):
        raise Refused("setting not allowed")
    if printing():
        raise Refused("a print is running")
    if not can_sudo():
        raise Refused("sudo needs a password there")
    if job_running():
        raise Refused("another installation is running there")
    for name in ("exit", "pid", "log"):
        try:
            os.unlink(job_path(name))
        except OSError:
            pass
    full = {k: v for k, v in os.environ.items() if not k.startswith(("OC_ITEM_", "OC_PLUGIN", "OC_SETUP", "OC_LOG"))}
    full.update(env, URL=OWNER + repo + ".git", REF=ref, PLUGINS=PLUGINS, OC_NO_PEER="1", OC_MDNS_NO_PEER="1", OC_WG_NO_PEER="1",
                GIT_TERMINAL_PROMPT="0", PATH=os.environ.get("PATH", "") + ":/usr/local/bin:/opt/bin:/opt/sbin:/usr/bin:/bin:/usr/sbin:/sbin")
    full.pop("LD_LIBRARY_PATH", None)           # FlashForge's breaks git
    pid = os.fork()
    if pid:
        os.waitpid(pid, 0)
        return
    # away from the server that asked: the installation may restart it
    try:
        os.setsid()
        if os.fork():
            os._exit(0)
        with open(job_path("pid"), "w") as f:
            f.write(str(os.getpid()))
        log = os.open(job_path("log"), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        null = os.open("/dev/null", os.O_RDWR)
        os.dup2(null, 0)
        os.dup2(log, 1)
        os.dup2(log, 2)
        os.closerange(3, 1024)
        os.chdir("/")
        code = 1
        try:
            p = subprocess.Popen(["sh", "-c", JOB], env=full, preexec_fn=os.setsid)
            try:
                code = p.wait(JOB_TIME)
            except subprocess.TimeoutExpired:
                os.killpg(p.pid, signal.SIGKILL)
                os.write(2, b"ERROR: it took too long and was stopped\n")
        finally:
            with open(job_path("exit.new"), "w") as f:
                f.write(str(code))
            os.rename(job_path("exit.new"), job_path("exit"))
    finally:
        os._exit(0)


def log(asked):
    at = asked.get("at", 0)
    if not isinstance(at, int) or at < 0:
        raise Refused("position not valid")
    code = None
    if not job_running():
        try:
            with open(job_path("exit")) as f:
                code = int(f.read())
        except (OSError, ValueError):
            code = 1
    try:
        with open(job_path("log"), "rb") as f:          # after the exit code: nothing of the output is lost
            f.seek(at)
            data = f.read(32768)
    except OSError:
        data = b""
    more = len(data) == 32768
    return {"text": data.decode("utf-8", "replace"), "at": at + len(data), "code": None if more else code}


def answer(text):
    """A request, as text, to its answer (a dict). Never raises."""
    try:
        asked = json.loads(text)
        if not isinstance(asked, dict):
            raise ValueError
        secret = key()
        if asked.get("do") == "challenge":
            return {"challenge": new_challenge()}
        body, challenge = asked.get("body"), asked.get("challenge")
        if not isinstance(body, str) or not take_challenge(challenge) or not hmac.compare_digest(
                sign(secret, "request", PEER, challenge, body), str(asked.get("sign", ""))):
            return {"error": "not signed with the key of the link"}
        try:
            what = json.loads(body)
            if what["do"] == "hello":
                out = {"ok": True, "host": ME, "sudo": can_sudo(), "printing": printing()}
            elif what["do"] == "install":
                start(what)
                out = {"ok": True}
            elif what["do"] == "log":
                out = log(what)
            else:
                raise Refused("unknown request")
        except Refused as e:
            out = {"error": str(e)}
        out = json.dumps(out)
        return {"body": out, "sign": sign(secret, "answer", ME, challenge, out)}
    except Refused as e:
        return {"error": str(e)}
    except (ValueError, KeyError, TypeError, OSError) as e:
        return {"error": "request not valid (%s)" % type(e).__name__}


# ---- the machine that asks ---------------------------------------------------------------------------------------
def post(host, data):
    request = urllib.request.Request("http://%s:%d/api/oc-setup" % (host, PORT), data=json.dumps(data).encode("utf-8"),
                                     headers={"Content-Type": "application/json"})
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=30) as r:
        return json.loads(r.read(1024 * 1024).decode("utf-8"))


def ask(host, what):
    secret = key()
    got = post(host, {"do": "challenge"})
    challenge = got.get("challenge")
    if not challenge:
        raise Refused(got.get("error") or "no answer")
    body = json.dumps(what)
    got = post(host, {"challenge": challenge, "body": body, "sign": sign(secret, "request", ME, challenge, body)})
    if "body" not in got:
        raise Refused(got.get("error") or "no answer")
    if not hmac.compare_digest(sign(secret, "answer", PEER, challenge, got["body"]), str(got.get("sign", ""))):
        raise Refused("the other machine does not have the same key")
    out = json.loads(got["body"])
    if out.get("error"):
        raise Refused(out["error"])
    return out


def address():
    """Of the other machine: the link knows it."""
    with open(os.path.join(PLUGINS, ".link.json")) as f:
        return json.load(f)["address"]


def check(host):
    there = ask(host, {"do": "hello"})
    if there.get("printing") or printing():
        raise Refused("a print is running")
    if not there.get("sudo"):
        raise Refused("sudo needs a password there")


def install(host, repo, ref, env):
    check(host)
    ask(host, {"do": "install", "repo": repo, "ref": ref, "env": env})
    at, end, quiet = 0, time.monotonic() + JOB_TIME + 60, 0
    while time.monotonic() < end:
        time.sleep(0.2 if quiet == 0 else 2)
        try:
            got = ask(host, {"do": "log", "at": at})
        except (OSError, ValueError, Refused):          # its server restarts when it is the one being updated
            quiet += 1
            if quiet > 60:
                raise Refused("it does not answer any more")
            continue
        quiet = 0 if got["text"] else 1
        at = got["at"]
        sys.stdout.write(got["text"])
        sys.stdout.flush()
        if got["code"] is not None:
            return got["code"]
    raise Refused("it took too long")


def main(argv):
    if argv == ["serve"]:
        sys.stdout.write(json.dumps(answer(sys.stdin.read(MAX))))
        return 0
    try:
        if argv[:1] == ["check"] and len(argv) < 3:
            check(argv[1] if argv[1:] else address())
            return 0
        if argv[:1] == ["install"] and len(argv) > 1:
            repo, rest, ref, env = argv[1], argv[2:], "", {}
            if rest[:1] == ["--ref"] and len(rest) > 1:
                ref, rest = rest[1], rest[2:]
            for one in rest:
                name, _, value = one.partition("=")
                env[name] = value
            return install(address(), repo, ref, env)
    except (Refused, OSError, ValueError, KeyError, TypeError) as e:
        print("no SSH-free setup: %s" % (e or type(e).__name__), file=sys.stderr)
        return 1
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

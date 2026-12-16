#!/usr/bin/env python3
"""Plugin list of the Dashboard: order, highlight, git state, job commands, URL checks."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

home = Path(tempfile.mkdtemp())
plugins_dir = home / "printer_data" / "plugins"
plugins_dir.mkdir(parents=True)
os.environ["HOME"] = str(home)
os.environ["OC_PLUGINS_DIR"] = str(plugins_dir)
binp = home / "bin"
binp.mkdir()
(binp / "oc-plugin").write_text("#!/bin/sh\necho fake\n")
(binp / "oc-plugin").chmod(0o755)
os.environ["PATH"] = str(binp) + ":" + os.environ["PATH"]


def plugin(pid, git_origin=None, **extra):
    d = plugins_dir / pid
    d.mkdir()
    (d / "opencreator-plugin.json").write_text(json.dumps({"id": pid, "name": pid.upper(), "version": "1.0", **extra}))
    if git_origin:
        g = lambda *a: subprocess.run(["git", "-C", str(d), *a], check=True, capture_output=True)
        g("init", "-q")
        g("add", ".")
        g("-c", "user.email=a@b", "-c", "user.name=t", "commit", "-qm", "i")
        g("remote", "add", "origin", git_origin)


plugin("zzz-other", repo="https://github.com/someone/zzz-other")
plugin("oc-tunneled-mdns", "https://github.com/pappicio/oc-tunneled-mdns.git")
plugin("aaa-first", "https://github.com/pappicio/aaa-first.git", open_link="http://x.local:1/")
(plugins_dir / ".data").mkdir()

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))
import plugins as P  # noqa: E402

fails = 0


def check(name, cond):
    global fails
    print(("PASS " if cond else "FAIL ") + name)
    fails += not cond


data = P.collect_plugins(force=True)
ids = [p["id"] for p in data["plugins"]]
check("manager first, mdns second, then by name", ids == ["oc-plugin-manager-for-SBC", "oc-tunneled-mdns", "aaa-first", "zzz-other"])
check("manager and mdns highlighted", [p["id"] for p in data["plugins"] if p["highlight"]] == ["oc-plugin-manager-for-SBC", "oc-tunneled-mdns"])
check("oc-plugin found", data["oc_plugin"] is True)
check("owner link", data["owner_url"] == "https://github.com/pappicio?tab=repositories")
mdns = data["plugins"][1]
check("git checkout detected", mdns["git"] and mdns["local_commit"] and mdns["repository"].endswith("oc-tunneled-mdns.git"))
zzz = data["plugins"][3]
check("folder without git uses 'repo'", not zzz["git"] and zzz["repository"] == "https://github.com/someone/zzz-other")
check("open_link read", data["plugins"][2]["open_link"] == "http://x.local:1/")
check("hidden folders skipped", ".data" not in ids)
(plugins_dir / "oc-tunneled-mdns" / "opencreator-plugin.json").write_text("{}")
check("dirty checkout detected", [p for p in P.collect_plugins(force=True)["plugins"] if p["id"] == "oc-tunneled-mdns"][0]["dirty"])

s, e = P.job_script("update", "aaa-first")
check("update runs oc-plugin update", e is None and "oc-plugin update aaa-first" in s)
s, e = P.job_script("force-update", "aaa-first")
check("force update discards tracked changes first", "checkout -- ." in s and s.index("checkout") < s.index("oc-plugin update"))
s, e = P.job_script("install-url", "https://github.com/pappicio/oc-cfg-sync")
check("install by URL", e is None and "oc-plugin install https://github.com/pappicio/oc-cfg-sync" in s)
for bad in ["https://x/$(id)", "http://github.com/a/b", "https://github.com/a/../b", "https://github.com/a/b;id", "file:///etc", ""]:
    check("bad URL refused: %r" % bad, P.job_script("install-url", bad)[0] is None)
check("unknown plugin refused", P.job_script("update", "nope")[1] == "Unknown plugin")
check("unknown action refused", P.job_script("rm", "aaa-first")[1] == "Unknown action")
s, e = P.job_script("pm-install", "")
check("manager install clones and runs install.sh", "git clone https://github.com/pappicio/oc-plugin-manager-for-SBC-" in s and "install.sh" in s)
check("empty password refused", P.check_password("") == "Password required")
check("version compare", P.version_tuple("1.10.0") > P.version_tuple("1.9.9"))

# the job runs in a pseudo-terminal: questions on /dev/tty are answered through the FIFO
if P.SCRIPT_BIN:
    import time
    d = Path(tempfile.mkdtemp())
    P.JOB_DIR = d
    secret = d / "secret"
    secret.write_text("pw\n")
    askpass = d / "askpass.sh"
    askpass.write_text("#!/bin/sh\ncat %s\n" % secret)
    askpass.chmod(0o700)
    cmds = d / "commands.sh"
    cmds.write_text("printf 'IP: ' > /dev/tty; read -r IP < /dev/tty\n"
                    "stty -echo < /dev/tty; printf 'password: ' > /dev/tty; read -r PW < /dev/tty; stty echo < /dev/tty; echo\n"
                    "echo \"got $IP ${#PW} $($SUDO_ASKPASS)\"\n")
    fifo = d / "input"
    os.mkfifo(fifo, 0o600)
    log, rc = d / "job.log", d / "job.rc"
    (d / "run.sh").write_text(P.make_runner(secret, askpass, cmds, fifo, log, rc))
    (d / "job").write_text("J")
    proc = subprocess.Popen(["/bin/sh", str(d / "run.sh")])

    def wait(text):
        for _ in range(100):
            if log.exists() and text in log.read_text(errors="replace"):
                return True
            time.sleep(0.05)
        return False
    check("terminal: question shown", wait("IP: "))
    check("terminal: answer sent", P.job_input("J", "10.0.0.5")["success"])
    wait("password: ")
    P.job_input("J", "hunter22")
    check("terminal: answers read", wait("got 10.0.0.5 8 pw"))
    proc.wait(timeout=10)
    check("terminal: exit code saved", rc.read_text().strip() == "0")
    check("terminal: typed password not echoed", "hunter22" not in log.read_text(errors="replace"))
    check("terminal: password file removed", not secret.exists())
    check("terminal: wrong job token refused", not P.job_input("X", "a")["success"])
else:
    print("SKIP terminal tests: script(1) missing")
sys.exit(1 if fails else 0)

#!/usr/bin/env python3
"""Plugin list of the Dashboard: order, highlight, git state, job commands, URL checks."""
import json
import os
import shutil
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
check("manager first, mdns second, then by name", ids[:4] == ["oc-plugin-manager-for-SBC", "oc-tunneled-mdns", "aaa-first", "zzz-other"])
check("only the manager highlighted: mdns is not needed any more", [p["id"] for p in data["plugins"] if p["highlight"]] == ["oc-plugin-manager-for-SBC"])
check("oc-plugin found", data["oc_plugin"] is True)
mdns = data["plugins"][1]
check("git checkout detected", mdns["git"] and mdns["local_commit"] and mdns["repository"].endswith("oc-tunneled-mdns.git"))
zzz = data["plugins"][3]
check("folder without git uses 'repo'", not zzz["git"] and zzz["repository"] == "https://github.com/someone/zzz-other")
check("open_link read", data["plugins"][2]["open_link"] == "http://x.local:1/")
check("hidden folders skipped", ".data" not in ids)
(plugins_dir / "oc-tunneled-mdns" / "opencreator-plugin.json").write_text("{}")
check("dirty checkout detected", [p for p in P.collect_plugins(force=True)["plugins"] if p["id"] == "oc-tunneled-mdns"][0]["dirty"])

# RAM: the program of the plugin, and with what it launches; nothing for the ones that do not run
import time
(plugins_dir / "ram").mkdir()
(plugins_dir / "ram" / "opencreator-plugin.json").write_text(json.dumps({"id": "ram", "name": "RAM", "version": "1", "startup": [{"name": "s", "exec": "s.py"}]}))
(plugins_dir / "ram" / "s.py").write_text("import subprocess, sys\nx = b'x' * (20 << 20)\nsubprocess.run([sys.executable, '-c', \"import time; y = b'y' * (30 << 20); time.sleep(20)\"])\n")
pr = subprocess.Popen(["sh", "-c", 'python3 "$1"; :', "oc-plugin:ram:s", str(plugins_dir / "ram" / "s.py")])
time.sleep(2)
rows = {p["id"]: p for p in P.collect_plugins(force=True)["plugins"]}
check("RAM of the plugin alone: %s kB" % rows["ram"]["ramKb"], 20 << 10 < rows["ram"]["ramKb"] < 32 << 10)
check("RAM with what it launched: %s kB" % rows["ram"]["ramTreeKb"], 50 << 10 < rows["ram"]["ramTreeKb"] < 72 << 10)
check("no RAM for what does not run", rows["aaa-first"]["ramKb"] is None and rows["oc-plugin-manager-for-SBC"]["ramKb"] is None)
t0 = time.time()
P.refresh_ram(list(rows.values()))
check("quick: %d ms" % ((time.time() - t0) * 1000), time.time() - t0 < 0.5)
subprocess.run(["pkill", "-P", str(pr.pid)])
pr.kill()
json.dumps(list(rows.values()))
# started from its folder with a relative name, as this monitor itself
(plugins_dir / "ram" / "s.py").write_text("import time\nx = b'x' * (20 << 20)\ntime.sleep(20)\n")
pr = subprocess.Popen(["sh", "-c", 'cd "$1"; python3 -u s.py; :', "oc-plugin:ram:s", str(plugins_dir / "ram")])
time.sleep(1.5)
P.refresh_ram(list(rows.values()))
check("RAM of a plugin started with a relative name: %s kB" % rows["ram"]["ramKb"], 20 << 10 < (rows["ram"]["ramKb"] or 0) < 32 << 10)
subprocess.run(["pkill", "-P", str(pr.pid)])
pr.wait()
# its own library counts, one that others use too does not
LOOK = "import mmap, sys, time\nkeep = []\nfor n in sys.argv[1:]:\n    f = open(n, 'rb'); m = mmap.mmap(f.fileno(), 0, prot=mmap.PROT_READ); keep.append(m); sum(m[::4096])\ntime.sleep(30)\n"
(plugins_dir / "ram" / "s.py").write_text(LOOK)
mine, common = plugins_dir / "ram" / "mine.so", home / "common.so"
mine.write_bytes(os.urandom(12 << 20)); common.write_bytes(os.urandom(24 << 20))
other = subprocess.Popen([sys.executable, "-c", LOOK, str(common)])
pr = subprocess.Popen([sys.executable, str(plugins_dir / "ram" / "s.py"), str(mine), str(common)])
time.sleep(2)
P.refresh_ram(list(rows.values()))
check("its own library counts, a common one does not: %s kB" % rows["ram"]["ramTreeKb"], 14 << 10 < (rows["ram"]["ramTreeKb"] or 0) < 24 << 10)
other.kill(); other.wait(); P._files.clear()
P.refresh_ram(list(rows.values()))
check("nobody else uses it any more: it counts: %s kB" % rows["ram"]["ramTreeKb"], 38 << 10 < (rows["ram"]["ramTreeKb"] or 0) < 48 << 10)
t0 = time.time(); P.refresh_ram(list(rows.values()))
check("quick from the second time: %d ms" % ((time.time() - t0) * 1000), time.time() - t0 < 0.3)
pr.kill()
pr.wait()
shutil.rmtree(str(plugins_dir / "ram"))

# service state as oc-plugin runs it: pid file + marker in /proc + last '===' log line
import time
run = plugins_dir / ".run"; run.mkdir(exist_ok=True)
logs = plugins_dir / ".logs"; logs.mkdir(exist_ok=True)
(plugins_dir / "svc").mkdir()
(plugins_dir / "svc" / "opencreator-plugin.json").write_text(json.dumps({"id": "svc", "name": "SVC", "version": "1",
    "startup": [{"name": "ok", "exec": "a.sh"}, {"name": "bad", "exec": "b.sh"}, {"name": "off", "exec": "c.sh"},
                {"name": "boot", "exec": "d.sh", "type": "once"}]}))
procs = []
for name in ("ok", "bad"):
    pr = subprocess.Popen(["sh", "-c", "sleep 30", "oc-plugin:svc:" + name])
    procs.append(pr)
    (run / ("svc.%s.pid" % name)).write_text(str(pr.pid))
(logs / "oc-plugin-svc-ok.log").write_text("=== now starting: a.sh\nhello\n")
(logs / "oc-plugin-svc-bad.log").write_text("=== now starting: b.sh\npython3: can't open file\n=== now exited (2), starting again in 5 s\n")
time.sleep(0.2)
svc = [p for p in P.collect_plugins(force=True)["plugins"] if p["id"] == "svc"][0]
st = {x["name"]: x["state"] for x in svc["services"]}
check("service running", st.get("ok") == "running")
check("service crash loop detected", st.get("bad") == "crashing" and "can't open file" in [x for x in svc["services"] if x["name"] == "bad"][0]["detail"])
check("service stopped", st.get("off") == "stopped")
check("boot task not watched", "boot" not in st)
(plugins_dir / "state.json").write_text(json.dumps({"disabled": ["svc"]}))
check("disabled plugin", all(x["state"] == "disabled" for x in [p for p in P.collect_plugins(force=True)["plugins"] if p["id"] == "svc"][0]["services"]))
(plugins_dir / "state.json").unlink()
P.collect_plugins(force=True)
(logs / "oc-plugin-svc-bad.log").write_text("=== x exited (127), starting again in 5 s\n=== y starting: b.sh\nok\n")
svc = [p for p in P.collect_plugins()["plugins"] if p["id"] == "svc"][0]
check("service state fresh even from cache", {x["name"]: x["state"] for x in svc["services"]}["bad"] == "running")
for pr in procs:
    pr.kill()

s, e = P.job_script("update", "aaa-first")
check("update runs oc-plugin update", e is None and "oc-plugin update aaa-first" in s)
s, e = P.job_script("force-update", "aaa-first")
check("force update discards tracked changes first", "checkout -- ." in s and s.index("checkout") < s.index("oc-plugin update"))
s, e = P.job_script("install-url", "https://github.com/pappicio/oc-cfg-sync")
check("install by URL", e is None and "oc-plugin install https://github.com/pappicio/oc-cfg-sync" in s)
for bad in ["https://x/$(id)", "http://github.com/a/b", "https://github.com/a/../b", "https://github.com/a/b;id", "file:///etc", ""]:
    check("bad URL refused: %r" % bad, P.job_script("install-url", bad)[0] is None)
check("unknown plugin refused", P.job_script("update", "nope")[1] == "Unknown plugin")
s, e = P.job_script("remove", "aaa-first")
check("remove keeps the data", e is None and "oc-plugin remove aaa-first --keep-data" in s)
s, e = P.job_script("remove-all", "aaa-first")
check("remove-all", e is None and "\noc-plugin remove aaa-first\n" in s)
check("remove: mdns can go", P.job_script("remove", "oc-tunneled-mdns")[1] is None)
check("remove: not the essential ones", P.ESSENTIAL == ("oc-tunneled-mode-monitor",))
check("essential ones: updated as before", P.job_script("update", "oc-tunneled-mdns")[1] is None)
check("remove: unknown plugin", P.job_script("remove", "nope")[1] == "Unknown plugin")
_get = P.moonraker_get
for want, st in (("idle", {}), ("busy", {"print_stats": {"state": "printing"}}), ("busy", {"print_stats": {"state": "paused"}}),
                 ("working", {"idle_timeout": {"state": "Printing"}}), ("working", {"manual_probe": {"is_active": True}}),
                 ("idle", {"idle_timeout": {"state": "Ready"}, "manual_probe": {"is_active": False}})):
    P.moonraker_get = lambda path, st=st: {"klippy_state": "ready"} if "info" in path else \
        {"status": {"print_stats": {"state": "standby"}, **st}}
    check("print state %s %s" % (want, st), P.print_state() == want)
P.moonraker_get = _get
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
# update check through git fetch (no GitHub API rate limit)
import tempfile
g = Path(tempfile.mkdtemp())
sh = lambda *a, cwd=g: subprocess.run(a, cwd=cwd, check=True, capture_output=True)
sh("git", "init", "-q", "--bare", "-b", "main", "origin.git")
sh("git", "clone", "-q", "origin.git", "work"); w = g / "work"
for c in (["config", "user.email", "t@t"], ["config", "user.name", "t"]): sh("git", *c, cwd=w)
(w / "a").write_text("1"); sh("git", "add", "a", cwd=w); sh("git", "commit", "-qm", "one", cwd=w); sh("git", "push", "-q", "origin", "main", cwd=w)
sh("git", "clone", "-q", "origin.git", "inst"); inst = g / "inst"
head = P.git(inst, "rev-parse", "HEAD")
r = P.check_git(inst, "main", head)
check("git check: up to date", r["remote_reachable"] and r["updates_available"] == 0 and r["local_ahead"] == 0)
(w / "a").write_text("2"); sh("git", "commit", "-qam", "two", cwd=w); sh("git", "push", "-q", "origin", "main", cwd=w)
r = P.check_git(inst, "main", head)
check("git check: 1 update, message", r["updates_available"] == 1 and r["remote_message"] == "two")
check("git check: files untouched", (inst / "a").read_text() == "1" and P.git(inst, "rev-parse", "HEAD") == head)
sh("git", "remote", "set-url", "origin", str(g / "missing.git"), cwd=inst)
r = P.check_git(inst, "main", head)
check("git check: unreachable reported", r["remote_reachable"] is False and r["error"].startswith("git fetch"))

# my_tunneled_plugins.json: the plugins of ours that are not installed; OpenCreator's catalog comes first
real = json.loads(P.MY_PLUGINS.read_text(encoding="utf-8"))["plugins"]
check("own list: valid, no doubles", len({e["id"] for e in real}) == len(real) > 15 and all(P.URL_RE.match(e["url"]) and e["name"] and e["description"] for e in real))
data = P.collect_plugins(force=True)
off = {p["id"]: p for p in data["available"]}
check("available: apart, not the installed ones", "oc-tunneled-mdns" not in off and "oc-tunneled-wled" in off and not any(p["id"] == "oc-tunneled-wled" for p in data["plugins"]))
check("available: not installed, with its repository", off["oc-tunneled-wled"]["installed"] is False and off["oc-tunneled-wled"]["repository"].endswith("/oc-tunneled-wled.git"))
(plugins_dir / ".catalog.json").write_text(json.dumps({"plugins": [
    {"id": "oc-tunneled-wled", "name": "Theirs", "url": "https://github.com/other/wled.git"},
    {"id": "renamed", "name": "Same repo", "url": "https://github.com/Pappicio/oc-tunneled-midi"}, {"id": 3}, "x"]}))
off = {p["id"]: p for p in P.collect_plugins()["available"]}
check("catalog first, by ID", off["oc-tunneled-wled"]["name"] == "Theirs" and off["oc-tunneled-wled"]["source"] == "unofficial")
check("only ours: own", off["oc-tunneled-spaghetti"]["source"] == "own")
src = {p["id"]: p.get("source") for p in P.collect_plugins()["plugins"]}
check("installed: own, or nowhere", src["oc-tunneled-mdns"] == "" and src["aaa-first"] == "" and src["oc-plugin-manager-for-SBC"] is None)
check("catalog first, by repository, no double", "renamed" in off and "oc-tunneled-midi" not in off)
P.MY_PLUGINS = home / "missing.json"
check("no list: nothing available, no error", P.collect_plugins()["available"] == [])

sys.exit(1 if fails else 0)

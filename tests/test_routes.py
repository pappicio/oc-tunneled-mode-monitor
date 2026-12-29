"""The whole monitor, as it runs, against a fake Creator: every address that the dashboard uses must get through."""
import json, os, re, sys, tempfile, threading, urllib.error, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
home = tempfile.mkdtemp()
os.makedirs(home + "/printer_data/config")
with open(home + "/printer_data/config/config.json", "w") as f: json.dump({"creator_ip": "127.0.0.1"}, f)
os.environ["HOME"] = home
sys.path[:0] = [ROOT, ROOT + "/backend"]
seen = []


class Creator(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self, body=None):
        seen.append((self.command, self.path, body, self.headers.get("X-OC-Update")))
        out = b'{"from": "creator"}'
        self.send_response(200); self.send_header("Content-Length", str(len(out))); self.end_headers(); self.wfile.write(out)
    def do_POST(self): self.do_GET(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))


def serve(kind):
    s = ThreadingHTTPServer(("127.0.0.1", 0), kind); threading.Thread(target=s.serve_forever, daemon=True).start(); return "http://127.0.0.1:%d" % s.server_port


import klipper_mode_monitor as monitor
import dashboard_server as dashboard
dashboard.CREATOR_API = serve(Creator)
me = serve(monitor.ToolchangesHandler)


def call(path, body=None):
    r = urllib.request.Request(me + path, None if body is None else json.dumps(body).encode(), {"X-OC-Update": "1", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=30) as x: return x.status, x.read()
    except urllib.error.HTTPError as e: return e.code, e.read()


bad = []
for path, there in dashboard.CREATOR_GET.items():
    if call(path) != (200, b'{"from": "creator"}') or seen[-1][:2] != ("GET", there): bad.append("GET " + path)
for path, there in dashboard.CREATOR_POST.items():
    if call(path, {"a": 1})[0] != 200 or seen[-1] != ("POST", there, {"a": 1}, "1"): bad.append("POST " + path)
with open(ROOT + "/frontend/dashboard.js", encoding="utf-8") as f: used = set(re.findall(r'new URL\("(/api/[^"]+)"', f.read()))
for path in sorted(used):
    if call(path)[0] == 404: bad.append("GET " + path + " (dashboard.js)")

# the screens: the command of a new API Server, or the address of an old one
class Screens(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0); asked.append((self.path, self.rfile.read(n).decode()))
        out = json.dumps(reply["cmd"] if "/cmd/" in self.path else {"success": True, "screen": "old"}).encode()
        self.send_response(reply["code"] if "/cmd/" in self.path else 200); self.send_header("Content-Length", str(len(out))); self.end_headers(); self.wfile.write(out)
asked, reply, there = [], {"code": 200, "cmd": {"success": True, "stdout": "switching to helix\n"}}, dashboard.CREATOR_API
dashboard.CREATOR_API = serve(Screens)
code, out = call("/api/screen/helix", {})
if (code, json.loads(out)["message"], asked) != (200, "switching to helix", [("/api/cmd/oc-screen", "helix")]): bad.append("screen: new API Server")
reply["cmd"] = {"success": False, "stderr": "a print is running\n"}; code, out = call("/api/screen/helix", {})
if (code, json.loads(out)["error"]) != (409, "a print is running"): bad.append("screen: refused")
reply["code"] = 404; code, out = call("/api/screen/happy", {})
if (code, json.loads(out)["screen"], asked[-1][0]) != (200, "old", "/api/screen/happy"): bad.append("screen: old API Server")
dashboard.CREATOR_API = there

# commands of this machine in tunneled mode
import sbc_commands
dashboard.is_tunneled = lambda: True
stats = {"code": 200, "body": {"result": {"status": {"print_stats": {"state": "printing"}}}}}
class Moonraker(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        out = json.dumps({"result": {"klippy_state": "shutdown"}} if self.path == "/server/info" else stats["body"]).encode()
        self.send_response(200 if self.path == "/server/info" else stats["code"])
        self.send_header("Content-Length", str(len(out))); self.end_headers(); self.wfile.write(out)
sbc_commands.MOONRAKER = serve(Moonraker)
sbc_commands.RESTART = ["touch", home + "/restarted"]
def expect(what, ok):
    if not ok: bad.append(what)
def order(name, **more):
    code, out = call("/api/oc-commands/run", dict(more, name=name)); return code, json.loads(out)
names = {c["name"]: c for c in json.loads(call("/api/oc-commands")[1])["commands"]}
expect("list without the Creator's", set(names) == {"restart-klipper.sh", "support-zip.sh"})
merged = sbc_commands.listing({"commands": [{"name": "oc-update", "available": True}, {"name": "restart-klipper.sh", "available": False}]})["commands"]
expect("merged list", [c["name"] for c in merged] == ["oc-update", "restart-klipper.sh", "support-zip.sh"] and all(c["available"] for c in merged))
expect("restart while printing", order("restart-klipper.sh")[0] == 409 and not os.path.exists(home + "/restarted"))
stats["code"] = 503
expect("restart of a stopped Klipper", order("restart-klipper.sh")[1].get("success") and os.path.exists(home + "/restarted"))
os.unlink(home + "/restarted"); there, sbc_commands.MOONRAKER = sbc_commands.MOONRAKER, "http://127.0.0.1:9"
expect("unknown state asks", order("restart-klipper.sh")[1].get("need_force") and not os.path.exists(home + "/restarted"))
expect("forced", order("restart-klipper.sh", force="1")[1].get("success") and os.path.exists(home + "/restarted"))
sbc_commands.RESTART = ["false"]; expect("failed restart is said", not order("restart-klipper.sh", force="1")[1]["success"])
expect("parameters refused", order("support-zip.sh", args="x")[0] == 400)
r = urllib.request.Request(me + "/api/oc-commands/run", b'{"name":"support-zip.sh"}')
try: urllib.request.urlopen(r); expect("header guard", False)
except urllib.error.HTTPError as e: expect("header guard", e.code == 403)
os.makedirs(home + "/printer_data/logs")
with open(home + "/printer_data/logs/klippy.log", "w") as f: f.write("x" * 3000000 + "\nend\napi_key = abc123\n")
with open(home + "/printer_data/config/moonraker.conf", "w") as f: f.write("[notifier a]\nurl: tgram://abc123\nevents: *\n")
os.symlink("/nowhere", home + "/printer_data/config/gone.cfg")
out = order("support-zip.sh")[1]
import zipfile
with zipfile.ZipFile(home + "/printer_data/config/support.zip") as z: files = {n: z.read(n).decode() for n in z.namelist()}
expect("support zip", out["success"] and "gone.cfg" in out["output"] and set(files) == {"logs/klippy.log", "config/moonraker.conf", "system.txt"})
expect("no secrets in it", not any("abc123" in t for t in files.values()) and "events: *" in files["config/moonraker.conf"] and len(files["logs/klippy.log"]) < 2000100)
expect("nothing left behind", sorted(os.listdir(home + "/printer_data/config")) == ["config.json", "gone.cfg", "moonraker.conf", "support.zip"])
expect("the others go to the Creator", order("restart-gui.sh") == (200, {"from": "creator"}) and seen[-1][1] == "/api/oc-commands/run")
dashboard.is_tunneled = lambda: False
expect("soc: all to the Creator", order("support-zip.sh") == (200, {"from": "creator"}) and call("/api/oc-commands")[1] == b'{"from": "creator"}')
print("addresses: %d of the page, %d + %d of the Creator" % (len(used), len(dashboard.CREATOR_GET), len(dashboard.CREATOR_POST)), "FAILED: " + ", ".join(bad) if bad else "PASS")
os._exit(bool(bad))

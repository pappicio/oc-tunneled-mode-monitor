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
print("addresses: %d of the page, %d + %d of the Creator" % (len(used), len(dashboard.CREATOR_GET), len(dashboard.CREATOR_POST)), "FAILED: " + ", ".join(bad) if bad else "PASS")
os._exit(bool(bad))

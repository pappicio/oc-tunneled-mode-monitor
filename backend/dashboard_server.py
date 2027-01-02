#!/usr/bin/env python3

import json
import logging
import os
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import URLError, HTTPError
from urllib.parse import quote, unquote, urlsplit, parse_qs
from plugins import (collect_plugins, discover_local_plugin_links, check_password, check_user,
                     start_job, job_status, job_input)
from urllib.request import Request, urlopen

import networks
import oc_net
import sbc_commands

BASE_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = BASE_DIR / "frontend"
ASSETS_DIR = BASE_DIR / "assets"

HOST = "0.0.0.0"
PORT = 8765

MOONRAKER = "http://127.0.0.1:7125"
SOC_MONITOR = "http://127.0.0.1:8765"
def load_creator_api():
    # Same file the monitor reads, wherever the project lives (config dir clone or ~/printer_data/plugins).
    config_path = Path(os.environ.get("OC_CONFIG_FILE")
                       or Path.home() / "printer_data" / "config" / "config.json")
    try:
        config = json.loads(config_path.read_text(encoding="utf-8"))
        creator = str(config["creator_ip"]).strip()
        if not creator:
            raise ValueError("empty creator_ip")
        return f"http://{creator}:8765"
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise RuntimeError(
            f"Unable to load Creator API address from {config_path}: {exc}"
        ) from exc


CREATOR_API = load_creator_api()
# Name used in links opened by the browser.
CREATOR_NAME = urlsplit(CREATOR_API).hostname


# Filled by the address thread of klipper_mode_monitor.py.
RADXA_IP = None


def load_network_info():
    host = urlsplit(CREATOR_API).hostname or ""
    return {
        "radxa_hostname": "opencreatorsbc.local",
        "radxa_ip": RADXA_IP,
        "creator_hostname": "opencreatorsoc.local",
        "creator_ip": host if host.replace(".", "").isdigit() else None,
    }


OBJECTS = [
    "webhooks", "print_stats", "display_status", "virtual_sdcard", "extruder", "heater_bed", "toolhead",
    "mcu", "mcu eboard", "mcu eheaterboard", "mcu levelboard",
    "temperature_sensor mainboard_mcu",
    "temperature_sensor toolhead_mcu",
    "heater_fan heat_fan", "heater_fan heat_fan1",
    "heater_fan heat_fan2", "heater_fan heat_fan3",
    "fan_generic pcb_fan", "fan_generic heat_ctl_fan",
    "fan_generic fanM106",
]

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] %(levelname)s %(message)s"
)


def fetch_json(url, timeout=4):
    try:
        with urlopen(url, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except (URLError, HTTPError, TimeoutError, OSError, ValueError) as exc:
        return {"_error": str(exc)}


def fetch_text(url, timeout=3):
    try:
        with urlopen(url, timeout=timeout) as response:
            return response.read().decode("utf-8").strip()
    except (URLError, HTTPError, TimeoutError, OSError) as exc:
        return None


PLUGIN_LINKS_DELAY = 10       # first request after the monitor starts
PLUGIN_LINKS_INTERVAL = 60    # then one request every minute
PLUGIN_LINKS_CACHE = {"plugins": []}


def refresh_plugin_links():
    """Combine Creator 5 plugin links with locally discovered project links."""
    global PLUGIN_LINKS_CACHE

    data = fetch_json(f"{CREATOR_API}/api/plugins", 10)

    # Keep the previous Creator list if its API is unavailable.
    creator_plugins = PLUGIN_LINKS_CACHE.get("plugins", [])

    if isinstance(data, dict) and isinstance(data.get("plugins"), list):
        creator_plugins = [
            {
                "id": p.get("id"),
                "name": p.get("name"),
                "open_link": p.get("open_link"),
            }
            for p in data["plugins"]
            if isinstance(p, dict) and p.get("open_link")
        ]

    merged = {}

    for plugin in creator_plugins:
        key = str(plugin.get("id") or plugin.get("open_link"))
        merged[key] = plugin

    # Read installed plugin manifests locally on the SBC. This is independent
    # of the Creator API and does not require the plugin folder to be a Git repo.
    try:
        for plugin in discover_local_plugin_links():
            key = str(plugin.get("id") or plugin.get("open_link"))
            merged[key] = plugin
    except Exception as exc:
        logging.warning("Local installed plugin discovery failed: %s", exc)


    PLUGIN_LINKS_CACHE = {"plugins": list(merged.values())}


def plugin_links_loop():
    time.sleep(PLUGIN_LINKS_DELAY)

    # One GitHub check after startup. Further checks are user-triggered.
    try:
        collect_plugins(force=True, remote=True)
    except Exception as exc:
        logging.warning("Initial GitHub check failed: %s", exc)

    while True:
        try:
            refresh_plugin_links()
        except Exception as exc:
            logging.warning("Plugin links refresh failed: %s", exc)
        time.sleep(PLUGIN_LINKS_INTERVAL)


threading.Thread(target=plugin_links_loop, name="plugin-links", daemon=True).start()


def dashboard_print_progress(status):
    # display_status follows M73 from the slicer; virtual_sdcard is the fallback.
    for name in ("display_status", "virtual_sdcard"):
        value = (status.get(name) or {}).get("progress")
        if isinstance(value, (int, float)):
            return value
    return None


def host_temperature():
    """This board, whatever it is, from the kernel: no section of the Klipper config is needed."""
    try:
        with open("/sys/class/thermal/thermal_zone0/temp", encoding="ascii") as f:
            return {"temperature": int(f.read()) / 1000}
    except (OSError, ValueError):
        return None


def collect_dashboard():
    query = "&".join(quote(name, safe="") for name in OBJECTS)
    printer_data = fetch_json(
        f"{MOONRAKER}/printer/objects/query?{query}"
    )
    printer_status = printer_data.get("result", {}).get("status", {})

    server_info = fetch_json(f"{MOONRAKER}/server/info")
    update_data = fetch_json(f"{MOONRAKER}/machine/update/status", 10)

    creator = fetch_json(f"{CREATOR_API}/api/status")
    soc_mode = fetch_text(f"{SOC_MONITOR}/status")

    mcu_names = [
        "mcu", "mcu eboard", "mcu eheaterboard", "mcu levelboard"
    ]

    fan_names = [
        "heater_fan heat_fan", "heater_fan heat_fan1",
        "heater_fan heat_fan2", "heater_fan heat_fan3",
        "fan_generic pcb_fan", "fan_generic heat_ctl_fan",
        "fan_generic fanM106",
    ]

    host_temp = host_temperature()
    temperatures = {
        "external_host": host_temp,
        "radxa": host_temp,
        "mainboard": printer_status.get("temperature_sensor mainboard_mcu"),
        "toolhead": printer_status.get("temperature_sensor toolhead_mcu"),
        "nozzle": printer_status.get("extruder"),
        "bed": printer_status.get("heater_bed"),
    }

    mcus = {
        name: {
            "connected": name in printer_status,
            "chip": printer_status.get(name, {}).get(
                "mcu_constants", {}
            ).get("MCU"),
        }
        for name in mcu_names
    }

    fans = {
        name: {
            "power": printer_status.get(name, {}).get("power"),
            "speed": printer_status.get(name, {}).get("speed"),
        }
        for name in fan_names
    }

    versions = update_data.get("result", {}).get("version_info", {})
    updates = []

    for name, info in versions.items():
        behind = info.get("commits_behind_count", 0)
        updates.append({
            "name": name,
            "version": info.get("version"),
            "remote_version": info.get("remote_version"),
            "commits_behind": behind,
            "dirty": info.get("is_dirty", False),
            "error": info.get("last_error", ""),
            "warnings": info.get("warnings", []),
        })

    mode = creator.get("mode")
    if mode not in ("soc", "tunneled"):
        mode = None

    soc = {
        "mode": (
            "tunneled" if soc_mode == "on"
            else "soc" if soc_mode == "off"
            else None
        ),
        "reachable": soc_mode is not None,
    }

    return {
        "printer": {
            "connected": server_info.get("result", {}).get(
                "klippy_connected", False
            ),
            "state": server_info.get("result", {}).get(
                "klippy_state", "unknown"
            ),
            "print": dict(
                printer_status.get("print_stats") or {},
                progress=dashboard_print_progress(printer_status)
            ),
            "webhooks": printer_status.get("webhooks", {}),
        },
        "temperatures": temperatures,
        "external_host_name": socket.gethostname(),
        "network": load_network_info(),
        "mcus": mcus,
        "fans": fans,
        "creator": {
            "reachable": "_error" not in creator,
            "mode": mode,
            "screen": creator.get("screen"),
            # this SBC is on the USB port of the printer; an API Server before 1.38.0 does not say it
            "usb": creator.get("usb_sbc", True),
            # 256 MB: no HelixScreen (API Server 1.39.0 or later)
            "small_memory": creator.get("small_memory") is True,
            "helix": creator.get("helix") is True,
        },
        "soc": soc,
        "updates": updates,
        "update_manager_busy": update_data.get("result", {}).get(
            "busy", False
        ),
        "errors": {
            "printer": printer_data.get("_error"),
            "updates": update_data.get("_error"),
        },
    }


def collect_synchronization():
    """Read-only comparison between the External Host and Creator 5."""
    external = {
        "toolchanges": fetch_text(f"{SOC_MONITOR}/api/toolchanges", 5),
        "nozzle_hours": fetch_json(f"{SOC_MONITOR}/api/nozzle_hours", 5),
        "firmware_res": fetch_json(f"{SOC_MONITOR}/api/firmware_res", 10),
    }

    mode_text = fetch_text(f"{SOC_MONITOR}/status", 4)
    mode = (
        "tunneled" if mode_text == "on"
        else "soc" if mode_text == "off"
        else None
    )

    creator = fetch_json(f"{CREATOR_API}/api/synchronization", 10)

    return {
        "success": True,
        "mode": mode,
        "sync_direction": (
            "Newest wins (both directions)" if mode in ("soc", "tunneled")
            else None
        ),
        "external_host": external,
        "creator": creator,
    }


def read_body(handler):
    # A function, not a method: the monitor calls DashboardHandler.do_POST
    # with its own handler class.
    try:
        length = int(handler.headers.get("Content-Length", "0"))
        if not 0 < length <= 4096:
            return {}
        data = json.loads(handler.rfile.read(length).decode("utf-8"))
        return data if isinstance(data, dict) else {}
    except (ValueError, AttributeError, OSError):
        return {}


# OpenCreator's commands live on the Creator: its API Server lists and runs them. In tunneled mode the ones about
# Klipper are of this machine (sbc_commands.py).
# /api/happyscreen: the page "Creator + SBC" of the touchscreen. The screen and that setting are on the Creator, in both modes.
CREATOR_GET = {"/api/happyscreen": "/api/happyscreen", "/api/oc-commands": "/api/oc-commands", "/api/creator-job": "/api/plugin-job"}
CREATOR_REPORT = "/api/creator-plugins"   # the Creator's plugins; ?check=1 asks every repository
CREATOR_POST = {"/api/happyscreen": "/api/happyscreen", "/api/creator-job": "/api/plugin-job", "/api/oc-commands/run": "/api/oc-commands/run", "/api/creator-job/input": "/api/plugin-job/input"}


SETUP_LOCK = threading.Lock()


def setup_request(handler):
    """scripts/oc_setup.py answers, as its own process: what it starts must outlive this monitor."""
    script = BASE_DIR / "scripts" / "oc_setup.py"
    try:
        length = int(handler.headers.get("Content-Length", "0"))
        if not 0 < length <= 16384:
            raise ValueError("length")
        with SETUP_LOCK:
            return subprocess.run([sys.executable, "-I", str(script), "serve"], input=handler.rfile.read(length),
                                  stdout=subprocess.PIPE, timeout=40, check=True).stdout
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        return json.dumps({"error": f"oc_setup.py failed ({type(exc).__name__})"})


def is_tunneled():
    return fetch_text(f"{SOC_MONITOR}/status", 4) == "on"


def sbc_command(handler, body):
    """Run a command of this machine; False when it is one of the Creator's."""
    name = body.get("name")
    if name not in sbc_commands.COMMANDS or not is_tunneled():
        return False
    if handler.headers.get("X-OC-Update") != "1":     # forged by another web page
        status, result = 403, {"success": False, "error": "Forbidden"}
    elif str(body.get("args") or "").strip():
        status, result = 400, {"success": False, "error": "This command takes no parameters"}
    else:
        status, result = sbc_commands.run(name, body.get("force") == "1")
    handler.send_data(status, json.dumps(result, ensure_ascii=False), "application/json; charset=utf-8")
    return True


def add_authors(data):
    """The report of the API Server has no author for the installed plugins: its plain list has it."""
    try:
        report = json.loads(data)
        plain = fetch_json(f"{CREATOR_API}/api/plugins", 10)
        authors = {p.get("id"): p.get("author") for p in plain["plugins"]}
        for p in report["plugins"]:
            p["author"] = p.get("author") or authors.get(p.get("id")) or ""
        return json.dumps(report, ensure_ascii=False).encode("utf-8")
    except (ValueError, KeyError, TypeError, AttributeError):
        return data


def forward_to_creator(handler, path, body=None, timeout=10, change=None):
    """Pass a request on, and the answer back as it is (errors too), or as change() returns it."""
    headers = {}
    if body is not None:
        headers["Content-Type"] = "application/json"
        # The Creator refuses a request without it (forged by another web page).
        if handler.headers.get("X-OC-Update") == "1":
            headers["X-OC-Update"] = "1"
    request = Request(CREATOR_API + path, headers=headers,
                      data=None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8"))
    try:
        with urlopen(request, timeout=timeout) as response:
            status, data = response.status, response.read()
        if change:
            data = change(data)
    except HTTPError as exc:
        status, data = exc.code, exc.read()
    except (URLError, TimeoutError, OSError) as exc:
        status, data = 502, json.dumps({"success": False, "error": f"Creator unreachable: {exc}"})
    handler.send_data(status, data, "application/json; charset=utf-8")


class DashboardHandler(BaseHTTPRequestHandler):

    def send_data(self, code, content, content_type):
        body = content if isinstance(content, bytes) else content.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed_url = urlsplit(self.path)
        path = unquote(parsed_url.path)

        if path == "/api/networks":
            self.send_data(200, json.dumps(networks.show(self.client_address[0])), "application/json; charset=utf-8")
            return

        if path == "/api/go-soc":
            self.send_response(302)
            self.send_header("Location", f"http://{urlsplit(CREATOR_API).hostname}:8765/go_soc")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            return

        if path == CREATOR_REPORT:
            check = parse_qs(parsed_url.query).get("check", ["0"])[0] == "1"
            forward_to_creator(self, "/api/plugins/report" + ("?check=1" if check else ""), timeout=240 if check else 30, change=add_authors)
            return

        if path == "/api/oc-commands" and is_tunneled():
            data = sbc_commands.listing(fetch_json(f"{CREATOR_API}/api/oc-commands", 10))
            self.send_data(200, json.dumps(data, ensure_ascii=False), "application/json; charset=utf-8")
            return

        if path in CREATOR_GET:
            forward_to_creator(self, CREATOR_GET[path])
            return

        if path == "/api/sbc-plugins/job-status":
            job = parse_qs(parsed_url.query).get("job", [""])[0]
            self.send_data(200, json.dumps(job_status(job), ensure_ascii=False),
                           "application/json; charset=utf-8")
            return

        if path == "/api/sbc-plugins":
            refresh = parse_qs(parsed_url.query).get("refresh", ["0"])[0] == "1"
            data = collect_plugins(force=refresh, remote=refresh)
            self.send_data(200, json.dumps(data, ensure_ascii=False),
                           "application/json; charset=utf-8")
            return

        if path == "/api/plugin-links":
            self.send_data(
                200,
                json.dumps(PLUGIN_LINKS_CACHE, ensure_ascii=False),
                "application/json; charset=utf-8",
            )
            return

        if path == "/api/synchronization":
            data = collect_synchronization()
            self.send_data(
                200,
                json.dumps(data, ensure_ascii=False),
                "application/json; charset=utf-8",
            )
            return

        if path == "/api/dashboard":
            data = collect_dashboard()
            self.send_data(
                200,
                json.dumps(data, ensure_ascii=False),
                "application/json; charset=utf-8",
            )
            return

        if path == "/":
            path = "/index.html"

        if path.startswith("/assets/"):
            file_path = ASSETS_DIR / path.removeprefix("/assets/")
        else:
            file_path = FRONTEND_DIR / path.lstrip("/")

        try:
            resolved = file_path.resolve()
            if not resolved.is_relative_to(BASE_DIR.resolve()):
                raise ValueError("Invalid path")
            if not resolved.is_file():
                raise FileNotFoundError()
            content_type = (
                "text/css; charset=utf-8" if resolved.suffix == ".css"
                else "application/javascript; charset=utf-8"
                if resolved.suffix == ".js"
                else "text/html; charset=utf-8"
                if resolved.suffix == ".html"
                else "application/octet-stream"
            )
            self.send_data(200, resolved.read_bytes(), content_type)
        except (OSError, ValueError):
            self.send_data(404, "Not found", "text/plain; charset=utf-8")

    def do_POST(self):
        path = unquote(urlsplit(self.path).path)
        sync_items = {
            "toolchanges",
            "nozzle_hours",
            "extruder",
            "zoffset",
        }
        sync_prefix = "/api/synchronization/"
        plugins_prefix = "/api/sbc-plugins/"

        if path == "/api/oc-setup":       # the Creator completes this machine, signed with the key of the link
            self.send_data(200, setup_request(self), "application/json; charset=utf-8")
            return

        if path in CREATOR_POST:
            body = read_body(self)
            if path == "/api/oc-commands/run" and sbc_command(self, body):
                return
            forward_to_creator(self, CREATOR_POST[path], body)
            return

        if path == "/api/sbc-plugins/job-input":
            body = read_body(self)
            if self.headers.get("X-OC-Update") != "1":
                result = {"success": False, "error": "Forbidden"}
            else:
                result = job_input(body.get("job"), body.get("text"))
            self.send_data(200, json.dumps(result, ensure_ascii=False),
                           "application/json; charset=utf-8")
            return

        if path == "/api/networks":
            body = read_body(self)
            code, result = 403, {"success": False, "error": "Forbidden"}
            if self.headers.get("X-OC-Update") == "1":
                error = check_user(body.get("user")) or check_password(body.get("password"))
                result["error"] = error
                if not error:
                    try:
                        networks.save(body.get("networks"))
                        code, result = 200, networks.show(self.client_address[0])
                    except ValueError as exc:
                        code, result["error"] = 400, str(exc)
                    except OSError as exc:
                        code, result["error"] = 500, "Unable to save: %s" % exc
            self.send_data(code, json.dumps(result), "application/json; charset=utf-8")
            return

        if path.startswith(plugins_prefix) and path != "/api/sbc-plugins/job-status":
            # /api/sbc-plugins/<action>[/<plugin id>]
            parts = path[len(plugins_prefix):].split("/", 1)
            action, target = parts[0], (parts[1] if len(parts) > 1 else "")
            force = parse_qs(urlsplit(self.path).query).get("force", ["0"])[0] == "1"
            body = read_body(self)
            password = body.get("password")
            # The custom header blocks requests forged by other web pages.
            if self.headers.get("X-OC-Update") != "1":
                result = {"success": False, "error": "Forbidden"}
            elif action not in ("pm-install", "pm-update", "update", "force-update", "install-url", "remove", "remove-all", "add-printer"):
                result = {"success": False, "error": "Unknown action"}
            else:
                error = check_user(body.get("user")) or check_password(password)
                if error:
                    result = {"success": False, "error": error}
                else:
                    if action == "install-url":
                        target = body.get("url", "")
                    result = start_job(action, target, password, force=force)
            self.send_data(200, json.dumps(result, ensure_ascii=False),
                           "application/json; charset=utf-8")
            return

        if path == "/api/go-soc":
            try:
                with urlopen(f"{CREATOR_API}/go_soc", timeout=15) as response:
                    self.send_data(
                        response.status,
                        response.read(),
                        response.headers.get(
                            "Content-Type",
                            "application/json; charset=utf-8",
                        ),
                    )
            except (URLError, HTTPError, TimeoutError, OSError) as exc:
                self.send_data(
                    502,
                    json.dumps({"success": False, "error": str(exc)}),
                    "application/json; charset=utf-8",
                )
            return

        if path.startswith(sync_prefix):
            item = path[len(sync_prefix):]
            if item not in sync_items:
                self.send_data(
                    404,
                    json.dumps({"success": False, "error": "Unknown sync item"}),
                    "application/json; charset=utf-8",
                )
                return

            request = __import__(
                "urllib.request", fromlist=["Request"]
            ).Request(
                f"{CREATOR_API}/api/synchronization/{item}",
                data=b"",
                headers={"Content-Length": "0"},
                method="POST",
            )

            try:
                with urlopen(request, timeout=30) as response:
                    self.send_data(
                        response.status,
                        response.read(),
                        response.headers.get(
                            "Content-Type",
                            "application/json; charset=utf-8",
                        ),
                    )
            except (URLError, HTTPError, TimeoutError, OSError) as exc:
                self.send_data(
                    502,
                    json.dumps({"success": False, "error": str(exc)}),
                    "application/json; charset=utf-8",
                )
            return

        screen_routes = {
            "/api/screen/grumpy": "grumpy",
            "/api/screen/helix": "helix",
            "/api/screen/happy": "happy",
            "/api/screen/remove-helix": "remove-helix",
            "/api/screen/status": "status",
        }

        screen = screen_routes.get(path)
        if screen is None:
            self.send_data(
                404,
                json.dumps({"success": False, "error": "Not found"}),
                "application/json; charset=utf-8",
            )
            return

        # API Server 1.31.0 or later: switched at once, or why not. It is told here because the macros and the page wait for it.
        try:
            with oc_net.send(Request(f"{CREATOR_API}/api/cmd/oc-screen", data=screen.encode(), method="POST"), timeout=10) as response:
                answer = json.loads(response.read())
            done = answer.get("success") is True
            said = str(answer.get("stdout" if done else "stderr") or "").strip()
            self.send_data(
                200 if done else 409,
                json.dumps({"success": done, "screen": screen, "message" if done else "error": said}),
                "application/json; charset=utf-8",
            )
            return
        except HTTPError as exc:
            if exc.code != 404:
                self.send_data(502, json.dumps({"success": False, "error": str(exc)}), "application/json; charset=utf-8")
                return
        except (URLError, TimeoutError, OSError, ValueError) as exc:
            self.send_data(502, json.dumps({"success": False, "error": str(exc)}), "application/json; charset=utf-8")
            return

        # an older one: only the file that the Display Manager of the printer watches
        request = __import__("urllib.request", fromlist=["Request"]).Request(
            f"{CREATOR_API}/api/screen/{screen}",
            data=b"",
            headers={"Content-Length": "0"},
            method="POST",
        )

        try:
            with urlopen(request, timeout=10) as response:
                body = response.read()
                content_type = response.headers.get(
                    "Content-Type", "application/json; charset=utf-8"
                )
                self.send_data(response.status, body, content_type)
        except (URLError, HTTPError, TimeoutError, OSError) as exc:
            self.send_data(
                502,
                json.dumps({"success": False, "error": str(exc)}),
                "application/json; charset=utf-8",
            )

    def log_message(self, fmt, *args):
        logging.info("%s - %s", self.address_string(), fmt % args)


if __name__ == "__main__":
    logging.info("OpenCreator Dashboard listening on %s:%s", HOST, PORT)
    ThreadingHTTPServer((HOST, PORT), DashboardHandler).serve_forever()

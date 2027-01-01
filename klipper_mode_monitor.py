#!/usr/bin/env python3

import glob
import json
import ipaddress
import os
import re
import stat
import tempfile
import time
import urllib.request
import subprocess
import shutil
import sys
import threading
import socket

from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

# ============================================================
# CONFIGURATION
# ============================================================

CONFIG_FILE = os.path.join(
    os.path.expanduser("~"), "printer_data/config",
    "config.json"
)

try:
    with open(CONFIG_FILE, "r", encoding="utf-8") as config_file:
        CONFIG = json.load(config_file)

    # Name (opencreatorsoc.local) or IPv4, as written in config.json.
    CREATOR_NAME = str(CONFIG["creator_ip"]).strip()
    if not re.fullmatch(r"[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*", CREATOR_NAME):
        raise ValueError("invalid creator_ip")
    API_PORT = 8765
    PORT = 8765

except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
    raise SystemExit(f"Invalid or missing configuration file {CONFIG_FILE}: {exc}")

_BACKEND_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "backend")
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)
import oc_net  # noqa: E402

# Current IPv4 for the connections: OpenCreator's link knows it, else the name; the name itself until it resolves.
CREATOR_IP = oc_net.linked()
if not CREATOR_IP:
    try:
        CREATOR_IP = socket.gethostbyname(CREATOR_NAME)
    except OSError:
        CREATOR_IP = CREATOR_NAME

API = f"http://{CREATOR_IP}:{API_PORT}/api/status"

INTERVAL = 5
DELAY = 20
API_RETURN_TIMEOUT = 180

HOST = "0.0.0.0"

TOOLCHANGES_FILE = os.path.join(os.path.expanduser("~"), "printer_data/config/toolchanges.txt")
TOOLCHANGES_PATH = "/api/toolchanges"
VARIABLES_FILE = os.path.join(os.path.expanduser("~"), "printer_data/config/c5_misc_variables.cfg")
NOZZLE_HOURS_PATH = "/api/nozzle_hours"

RADXA_TEMP_FILE = "/sys/class/thermal/thermal_zone0/temp"
CREATOR_TEMP_URL = f"http://{CREATOR_IP}:{API_PORT}/api/pitemp/"

MDNS_HOST = "opencreatorsoc.local"
RADXA_MDNS_HOST = "opencreatorsbc.local"
MDNS_CHECK_INTERVAL = 60
NAVI_FILE = os.path.join(
    os.path.expanduser("~"),
    "printer_data/config/.theme/navi.json"
)


NOTIFIER_CFG = os.path.join(
    os.path.expanduser("~"),
    "printer_data/config/my-printer.cfg",
)

MAX_TOOLCHANGES_SIZE = 4096

# ============================================================
# LOGGING
# ============================================================

def log(message):
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{now}] {message}", flush=True)


# ============================================================
# CREATOR 5 IP MONITOR
# ============================================================

def atomic_write_json(path, data, indent):
    old_mode = stat.S_IMODE(os.stat(path).st_mode)
    directory = os.path.dirname(path)

    fd, temp_path = tempfile.mkstemp(
        prefix=".mdns-", suffix=".tmp", dir=directory
    )

    try:
        os.fchmod(fd, old_mode)

        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=indent, ensure_ascii=False)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())

        os.replace(temp_path, path)
        temp_path = None

    finally:
        if temp_path and os.path.exists(temp_path):
            os.unlink(temp_path)


MDNS_LAST_STATE = {}


def mdns_log(key, message):
    """Log only when the message for this key changes (no spam every minute)."""
    if MDNS_LAST_STATE.get(key) != message:
        MDNS_LAST_STATE[key] = message
        log(message)


def resolve_ipv4(host):
    known = oc_net.known(host)
    if known:
        mdns_log(host, "%s: %s" % (host, known))
        return known
    try:
        addresses = socket.getaddrinfo(
            host, API_PORT, socket.AF_INET, socket.SOCK_STREAM
        )
        address = str(ipaddress.IPv4Address(addresses[0][4][0]))
        mdns_log(host, "mDNS %s: %s" % (host, address))
        return address
    except (OSError, ValueError, IndexError) as exc:
        mdns_log(host, "mDNS lookup failed for %s: %s" % (host, exc))
        return None


def get_local_radxa_ipv4():
    """This machine, as the printer sees it; else what wlan0 has."""
    mine = oc_net.own()
    if mine:
        return mine
    try:
        result = subprocess.run(
            ["ip", "-4", "-o", "addr", "show", "dev", "wlan0", "scope", "global"],
            capture_output=True,
            text=True,
            timeout=5,
            check=True
        )
        for address in re.findall(r"\binet\s+(\d{1,3}(?:\.\d{1,3}){3})/", result.stdout):
            try:
                ip = ipaddress.IPv4Address(address)
                if not ip.is_loopback and not ip.is_link_local:
                    mdns_log("radxa-local-ip", "Radxa wlan0 IPv4: " + str(ip))
                    return str(ip)
            except ipaddress.AddressValueError:
                continue
    except (OSError, subprocess.SubprocessError) as exc:
        mdns_log("radxa-local-ip", "Unable to read Radxa wlan0 IPv4: " + str(exc))
    return None


def apply_creator_ip(address):
    """Use the new Creator address in memory (monitor and dashboard)."""
    global CREATOR_IP, API, CREATOR_TEMP_URL

    CREATOR_IP = address
    API = f"http://{address}:{API_PORT}/api/status"
    CREATOR_TEMP_URL = f"http://{address}:{API_PORT}/api/pitemp/"

    dashboard_module = sys.modules.get("dashboard_server")
    if dashboard_module is not None:
        dashboard_module.CREATOR_API = f"http://{address}:{API_PORT}"
        dashboard_module.CREATOR_NAME = CREATOR_NAME

    # IP gia' risolto per oc-bridge e per gli altri plugin: niente mDNS a ogni richiesta
    bridge_module = sys.modules.get("bridge")
    if bridge_module is not None:
        try:
            bridge_module.data_put("creator_ip", address)
        except Exception as exc:
            log("Bridge: unable to store creator_ip: %s" % exc)


def save_creator_ip(name):
    with open(CONFIG_FILE, "r", encoding="utf-8") as f:
        config_data = json.load(f)
    if not isinstance(config_data, dict):
        raise ValueError("Invalid config.json structure")

    changed = config_data.pop("radxa_ip", None) is not None
    if config_data.get("creator_ip") != name:
        config_data["creator_ip"] = name
        changed = True
    if changed:
        atomic_write_json(CONFIG_FILE, config_data, 4)
        log("config.json updated: %s" % name)


def update_navi(address):
    """Update only the SoC Mode entry of the Mainsail menu."""
    if not os.path.isfile(NAVI_FILE):
        return
    with open(NAVI_FILE, "r", encoding="utf-8") as f:
        navigation = json.load(f)
    if not isinstance(navigation, list):
        raise ValueError("Invalid navi.json structure")

    changed = False
    wanted = MDNS_HOST if names.on() else address
    for item in navigation:
        if not isinstance(item, dict) or item.get("title") != "SoC Mode":
            continue
        href = item.get("href")
        if not isinstance(href, str):
            continue
        parsed = urlparse(href)
        hostname = parsed.hostname
        if not hostname:
            continue
        if hostname.lower() != MDNS_HOST.lower():
            try:
                ipaddress.IPv4Address(hostname)
            except ValueError:
                continue
        netloc = wanted + (":%d" % parsed.port if parsed.port else "")
        new_href = parsed._replace(netloc=netloc).geturl()
        if new_href != href:
            item["href"] = new_href
            changed = True

    if changed:
        atomic_write_json(NAVI_FILE, navigation, 2)
        log("navi.json updated: %s" % wanted)


# Creator plugins with a web page: listed in the tunneled Mainsail menu too.
PLUGIN_LINKS = (
    ("OpenCreator Commander", 8088, "",
     "M3,4H21V16H3V4M5,6V14H19V6H5M8,18H16V20H8V18Z", 90),
    ("OC Notifier", 8888, "/",
     "M12,8A4,4 0 1,0 12,16A4,4 0 1,0 12,8M12,2A10,10 0 1,0 12,22A10,10 0 0,0 12,2Z", 91),
    ("Touchscreen Server", 8085, "",
     "M21,16H3V4H21M21,2H3C1.89,2 1,2.89 1,4V16A2,2 0 0,0 3,18H10V20H8V22H16V20H14V18H21A2,2 0 0,0 23,16V4C23,2.89 22.1,2 21,2Z", 92),
)


def port_open(address, port):
    try:
        with socket.create_connection((address, port), timeout=2):
            return True
    except OSError:
        return False


def add_plugin_links(address):
    """Add the missing menu entries for the plugins answering on the Creator."""
    if not os.path.isfile(NAVI_FILE):
        return
    with open(NAVI_FILE, "r", encoding="utf-8") as f:
        navigation = json.load(f)
    if not isinstance(navigation, list):
        raise ValueError("Invalid navi.json structure")

    changed = False
    wanted = MDNS_HOST if names.on() else address
    for title, port, path, icon, position in PLUGIN_LINKS:
        present = False
        for item in navigation:
            if not isinstance(item, dict):
                continue
            try:
                parsed = urlparse(str(item.get("href", "")))
                host, item_port = parsed.hostname, parsed.port
            except ValueError:
                host, item_port = None, None
            if item_port == port and host in (MDNS_HOST, address):
                present = True
                if host != wanted:
                    item["href"] = parsed._replace(
                        netloc="%s:%d" % (wanted, port)).geturl()
                    changed = True
            elif item.get("title") == title:
                present = True

        if not present and port_open(address, port):
            navigation.append({
                "title": title,
                "href": "http://%s:%d%s" % (wanted, port, path),
                "target": "_blank",
                "icon": icon,
                "position": position,
            })
            changed = True
            log("navi.json: added %s" % title)

    if changed:
        atomic_write_json(NAVI_FILE, navigation, 2)


def refresh_menu(address):
    """The links of the plugins of both machines follow their addresses."""
    oc_navi.NAVI = NAVI_FILE
    oc_navi.main(["refresh"])


def has_klipper():
    """Klipper on this machine: without it, it only runs plugins for a printer in SoC mode. Looked at again every minute."""
    home = os.path.expanduser("~")
    return (any(os.path.isdir(os.path.join(home, name, "klippy")) for name in ("klipper", "kalico"))
            or any(glob.glob(folder + "/klipper*.service") for folder in ("/etc/systemd/system", "/lib/systemd/system")))


def tell_klipper():
    """On the board of the Creator: its API Server refuses tunneled mode when there is no Klipper here."""
    value = "1" if has_klipper() else "0"
    bridge.data_put("sbc_klipper", value)           # here too: the installers of the printer read it
    bridge.remote_put("sbc_klipper", value, base="http://%s:%d" % (CREATOR_IP, API_PORT))


def drop_printer_folder():
    """OpenCreator's own copying of the settings brings the folder api-server of the printer here too, where nothing uses it. Its
    next copy to the printer would put these old files over the new ones, and bring back those of removed plugins."""
    folder = os.path.join(os.path.expanduser("~"), "printer_data/config/api-server")
    if not os.path.isdir(folder) or os.path.islink(folder):
        return
    for path in glob.glob(glob.escape(folder) + "/*.cfg"):
        os.unlink(path)
    if not os.listdir(folder):
        os.rmdir(folder)
        log("config/api-server: a copy of the printer's folder, removed")


def local_names_monitor():
    """The tick "local names" is the same on both machines; when it changes, the menu follows at once."""
    before = names.on()
    while True:
        try:
            drop_printer_folder()
        except OSError as exc:
            mdns_log("api-server-folder", "config/api-server not removed: %s" % exc)
        try:
            names.keep_equal("http://%s:%d" % (CREATOR_IP, API_PORT) if CREATOR_IP else None)
        except Exception as exc:
            mdns_log("local-names", "Local names, the Creator was not asked: %s" % exc)
        if names.on() != before:
            before = not before
            try:
                update_navi(CREATOR_IP)
                refresh_menu(CREATOR_IP)
            except Exception as exc:
                log("Local names, menu not changed: %s" % exc)
        time.sleep(5)


def mdns_host_monitor():
    global CREATOR_NAME

    bridge.data_put("sbc_klipper", "1" if has_klipper() else "0")
    oc_navi.NAVI = NAVI_FILE
    oc_navi.clean()         # the old copies of the menu, also when the Creator does not answer

    while True:
        creator_ip = resolve_ipv4(MDNS_HOST)
        radxa_ip = get_local_radxa_ipv4() or resolve_ipv4(RADXA_MDNS_HOST)

        # Cached for the dashboard, which must not wait for mDNS on each load.
        dashboard_module = sys.modules.get("dashboard_server")
        if dashboard_module is not None:
            dashboard_module.RADXA_IP = radxa_ip

        if creator_ip:
            # The address goes into the files: no name needed.
            CREATOR_NAME = MDNS_HOST
            # Memory first, then each file on its own.
            apply_creator_ip(creator_ip)
            try:
                add_plugin_links(creator_ip)
                MDNS_LAST_STATE.pop("add_plugin_links", None)
            except Exception as exc:
                mdns_log("add_plugin_links", "Menu links error: %s" % exc)

            try:
                tell_klipper()
            except Exception as exc:
                mdns_log("tell_klipper", "Creator not told about Klipper: %s" % exc)

            for step in (refresh_menu, save_creator_ip, update_navi):
                try:
                    step(creator_ip)
                    MDNS_LAST_STATE.pop(step.__name__, None)
                except Exception as exc:
                    mdns_log(step.__name__,
                             "mDNS %s error: %s" % (step.__name__, exc))
        elif CREATOR_NAME != MDNS_HOST:
            # Manually configured host: only follow its address.
            address = resolve_ipv4(CREATOR_NAME)
            if address:
                apply_creator_ip(address)
                try:
                    tell_klipper()
                except Exception:
                    pass

        time.sleep(MDNS_CHECK_INTERVAL)


# ============================================================
# TOOLCHANGES VALIDATION
# ============================================================

def validate_toolchanges(content):

    if isinstance(content, bytes):
        content = content.decode("utf-8")

    if len(content.encode("utf-8")) > MAX_TOOLCHANGES_SIZE:
        raise ValueError("toolchanges.txt is too large")

    values = {}

    for line in content.splitlines():

        if not line.strip():
            continue

        match = re.fullmatch(
            r"\s*(Total|T[0-3])\s*:\s*(\d+)\s*",
            line
        )

        if not match:
            raise ValueError("Invalid toolchanges.txt format")

        key = match.group(1)

        if key in values:
            raise ValueError("Duplicate value: " + key)

        values[key] = int(match.group(2))

    required = ("Total", "T0", "T1", "T2", "T3")

    if any(key not in values for key in required):
        raise ValueError("Incomplete toolchanges.txt")

    if values["Total"] != sum(
        values[key] for key in ("T0", "T1", "T2", "T3")
    ):
        raise ValueError("Total does not match the sum of T0-T3")

    return values


# ============================================================
# TOOLCHANGES FILE
# ============================================================

def read_nozzle_hours():
    values = {}

    with open(VARIABLES_FILE, "r", encoding="utf-8") as f:
        for line in f:
            match = re.fullmatch(
                r"\s*nozzle_seconds_t([0-3])\s*=\s*(\d+)\s*",
                line
            )
            if match:
                values["nozzle_seconds_t" + match.group(1)] = int(match.group(2))

    required = [f"nozzle_seconds_t{i}" for i in range(4)]
    if any(key not in values for key in required):
        raise ValueError("Variabili nozzle_seconds_t0..t3 incomplete")

    return values


def atomic_write_nozzle_hours(values):

    keys = ["nozzle_seconds_t%d" % i for i in range(4)]

    if not isinstance(values, dict):
        raise ValueError("Invalid nozzle hours format")

    for key in keys:
        value = values.get(key)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError("Invalid value for " + key)

    with open(VARIABLES_FILE, "r", encoding="utf-8") as f:
        lines = f.readlines()

    found = dict((key, 0) for key in keys)
    updated = []

    for line in lines:
        replaced = False

        for key in keys:
            match = re.match(
                r"^(\s*" + re.escape(key) + r"\s*=\s*)\d+(\s*(?:#.*)?)(\r?\n)?$",
                line
            )

            if match:
                found[key] += 1
                updated.append(
                    match.group(1) + str(values[key]) +
                    match.group(2) + (match.group(3) or "")
                )
                replaced = True
                break

        if not replaced:
            updated.append(line)

    for key, count in found.items():
        if count != 1:
            raise ValueError(
                "%s deve comparire una sola volta (trovato %d)" % (key, count)
            )

    content = "".join(updated).encode("utf-8")

    with open(VARIABLES_FILE, "rb") as f:
        previous = f.read()

    if previous == content:
        return False

    file_stat = os.stat(VARIABLES_FILE)
    shutil.copy2(VARIABLES_FILE, VARIABLES_FILE + ".bak")

    directory = os.path.dirname(VARIABLES_FILE)
    fd, temporary_path = tempfile.mkstemp(
        prefix=".nozzle-hours-",
        suffix=".tmp",
        dir=directory
    )

    try:
        with os.fdopen(fd, "wb") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())

        os.chown(temporary_path, file_stat.st_uid, file_stat.st_gid)
        os.chmod(temporary_path, stat.S_IMODE(file_stat.st_mode))
        os.replace(temporary_path, VARIABLES_FILE)

    except Exception:
        try:
            os.unlink(temporary_path)
        except OSError:
            pass
        raise

    return True


def read_toolchanges():

    with open(TOOLCHANGES_FILE, "rb") as f:
        content = f.read(MAX_TOOLCHANGES_SIZE + 1)

    validate_toolchanges(content)

    return content



def read_radxa_temperature():

    with open(RADXA_TEMP_FILE, "r") as f:
        value = f.read().strip()

    if not value.isdigit():
        raise ValueError("Invalid SoC temperature value")

    return value

def send_radxa_temperature():
    # Nuovo canale: /api/data/sbc_temp (bridge). Se la Creator ha un api-server
    # vecchio (404), ricade su /api/pitemp.
    use_bridge = True
    last_error = None
    while True:
        try:
            temperature = read_radxa_temperature()
            if use_bridge:
                code, result = bridge.remote_put(
                    "sbc_temp", temperature, base=f"http://{CREATOR_IP}:{API_PORT}")
                if code == 404 and result.get("error") == "Endpoint not found":
                    use_bridge = False
                    log("Creator api-server without bridge: falling back to /api/pitemp")
                    continue
                if code != 200:
                    raise RuntimeError(result.get("error") or "HTTP %s" % code)
            else:
                request = urllib.request.Request(
                    CREATOR_TEMP_URL,
                    data=temperature.encode("utf-8"),
                    headers={"Content-Type": "text/plain"},
                    method="POST"
                )
                with urllib.request.urlopen(request, timeout=5) as response:
                    response.read()
            last_error = None
        except Exception as exc:
            # logga solo quando l'errore cambia, non ogni secondo
            if str(exc) != last_error:
                log("Error sending SoC temperature to Creator: %s" % exc)
                last_error = str(exc)
        time.sleep(1)


def atomic_write_toolchanges(content):

    data = content.encode("utf-8") if isinstance(content, str) else content

    validate_toolchanges(data)

    if not os.path.isfile(TOOLCHANGES_FILE):
        raise RuntimeError("toolchanges.txt file not found")

    with open(TOOLCHANGES_FILE, "rb") as f:
        previous = f.read(MAX_TOOLCHANGES_SIZE + 1)

    if previous == data:
        return False

    file_stat = os.stat(TOOLCHANGES_FILE)

    # Backup creato dall'utente pi
    shutil.copy2(
        TOOLCHANGES_FILE,
        TOOLCHANGES_FILE + ".bak"
    )

    directory = os.path.dirname(TOOLCHANGES_FILE)

    fd, temporary_path = tempfile.mkstemp(
        prefix=".toolchanges-",
        suffix=".tmp",
        dir=directory
    )

    try:

        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())

        os.chmod(
            temporary_path,
            stat.S_IMODE(file_stat.st_mode)
        )

        os.replace(
            temporary_path,
            TOOLCHANGES_FILE
        )

    except Exception:

        try:
            os.unlink(temporary_path)
        except OSError:
            pass

        raise

    return True


# ============================================================
# HTTP SERVER
# ============================================================

class ToolchangesHandler(BaseHTTPRequestHandler):

    server_version = "Creator5Toolchanges/1.0"

    def log_message(self, fmt, *args):

        log("[HTTP] %s - %s" % (
            self.client_address[0],
            fmt % args
        ))

    def send_json(self, code, data):

        body = json.dumps(
            data,
            ensure_ascii=False
        ).encode("utf-8")

        self.send_response(code)
        self.send_header(
            "Content-Type",
            "application/json; charset=utf-8"
        )
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_text(self, code, text):

        body = text.encode("utf-8")

        self.send_response(code)
        self.send_header(
            "Content-Type",
            "text/plain; charset=utf-8"
        )
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def check_access(self):
        try:
            address = ipaddress.ip_address(self.client_address[0])
            allowed = (
                address.is_loopback
                or any(address in network for network in LAN_NETWORKS)
                or networks.allowed(self.client_address[0])
            )
        except ValueError:
            allowed = False

        if not allowed:
            self.send_json(403, networks.denied(self.client_address[0]))
            return False

        return True

    def do_GET(self):

        if not self.check_access():
            return

        path = urlparse(self.path).path

        # Legacy endpoint compatibility
        if path == "/status":

            mode = get_mode(log_errors=False)

            if mode is None:
                self.send_text(503, "unknown")
            else:
                self.send_text(
                    200,
                    "on" if mode == "tunneled" else "off"
                )

            return



        if path == NOZZLE_HOURS_PATH:
            try:
                body = json.dumps(read_nozzle_hours()).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
                log("Nozzle hours values sent to Creator")
            except Exception as exc:
                log("Error reading nozzle hours: %s" % exc)
                self.send_json(500, {"success": False, "error": str(exc)})
            return

        if path != TOOLCHANGES_PATH:

            self.send_json(404, {
                "success": False,
                "error": "Endpoint not found"
            })

            return

        try:

            content = read_toolchanges()

            self.send_response(200)
            self.send_header(
                "Content-Type",
                "text/plain; charset=utf-8"
            )
            self.send_header(
                "Content-Length",
                str(len(content))
            )
            self.send_header("Cache-Control", "no-store")
            self.end_headers()

            self.wfile.write(content)

            log("toolchanges.txt sent to Creator")

        except Exception as exc:

            log("Error reading toolchanges.txt: %s" % exc)

            self.send_json(500, {
                "success": False,
                "error": str(exc)
            })

    def do_POST(self):

        if not self.check_access():
            return

        path = urlparse(self.path).path

        if path == NOZZLE_HOURS_PATH:
            try:
                length = int(self.headers.get("Content-Length", "0"))

                if length <= 0 or length > 1024:
                    raise ValueError("Invalid request size")

                content = self.rfile.read(length)
                if len(content) != length:
                    raise ValueError("Incomplete transfer")

                values = json.loads(content.decode("utf-8"))
                changed = atomic_write_nozzle_hours(values)

                log("Nozzle hours received from Creator (changed=%s)" % changed)

                self.send_json(200, {
                    "success": True,
                    "changed": changed,
                    "values": values
                })

            except Exception as exc:
                log("Error saving nozzle hours: %s" % exc)
                self.send_json(400, {
                    "success": False,
                    "error": str(exc)
                })

            return

        if path != TOOLCHANGES_PATH:
            self.send_json(404, {
                "success": False,
                "error": "Endpoint not found"
            })
            return

        try:

            length = int(
                self.headers.get("Content-Length", "0")
            )

            if length <= 0 or length > MAX_TOOLCHANGES_SIZE:
                raise ValueError("Invalid request size")

            content = self.rfile.read(length)

            if len(content) != length:
                raise ValueError("Incomplete transfer")

            values = validate_toolchanges(content)

            changed = atomic_write_toolchanges(content)

            log(
                "toolchanges.txt received from Creator "
                "(changed=%s, Total=%s)" %
                (changed, values["Total"])
            )

            self.send_json(200, {
                "success": True,
                "changed": changed,
                "values": values
            })

        except Exception as exc:

            log("Error saving toolchanges.txt: %s" % exc)

            self.send_json(400, {
                "success": False,
                "error": str(exc)
            })


# ============================================================
# START TOOLCHANGES SERVER
# ============================================================

def start_toolchanges_server():

    server = ThreadingHTTPServer(
        (HOST, PORT),
        ToolchangesHandler
    )

    server.daemon_threads = True

    thread = threading.Thread(
        target=server.serve_forever,
        name="toolchanges-http",
        daemon=True
    )

    thread.start()

    log("Toolchanges server listening on %s:%s" % (HOST, PORT))

    return server


# ============================================================
# CREATOR MODE
# ============================================================

def get_mode(log_errors=True):

    try:

        req = urllib.request.Request(
            API,
            headers={"Cache-Control": "no-cache"}
        )

        with urllib.request.urlopen(req, timeout=5) as response:

            data = json.loads(
                response.read().decode("utf-8")
            )

            mode = data.get("mode")

            return mode if mode in ("soc", "tunneled") else None

    except Exception as exc:

        if log_errors:
            log("Creator API unreachable: %s" % exc)

        return None


# ============================================================
# KLIPPER RESTART
# ============================================================

def restart_klipper():

    log("Restarting Klipper on Radxa...")

    try:

        result = subprocess.run(
            [
                "/usr/bin/sudo",
                "-n",
                "/usr/bin/systemctl",
                "restart",
                "klipper.service"
            ],
            capture_output=True,
            text=True,
            timeout=60
        )

        if result.returncode == 0:
            log("Klipper restarted successfully.")
        else:
            log(
                "Klipper restart error (code %s): %s" %
                (result.returncode, result.stderr.strip())
            )

    except Exception as exc:

        log("Klipper restart error: %s" % exc)


# ============================================================
# WAIT FOR CREATOR REBOOT
# ============================================================

def wait_for_mode_after_switch():

    deadline = time.monotonic() + DELAY
    saw_unreachable = False

    log(
        "Waiting %s seconds before checking Creator reboot..."
        % DELAY
    )

    while time.monotonic() < deadline:

        time.sleep(
            min(
                INTERVAL,
                max(0, deadline - time.monotonic())
            )
        )

        mode = get_mode(log_errors=False)

        if mode == "soc":
            log("Switched back to SoC: Klipper restart cancelled.")
            return "soc"

        if mode is None:
            saw_unreachable = True

    if saw_unreachable:
        log(
            "Creator API temporarily unreachable: "
            "waiting for boot to complete."
        )

    recovery_deadline = time.monotonic() + API_RETURN_TIMEOUT

    while time.monotonic() < recovery_deadline:

        mode = get_mode(log_errors=False)

        if mode == "tunneled":
            log("Creator API available again in Tunneled mode.")
            return "tunneled"

        if mode == "soc":
            log("SoC mode detected: Klipper restart cancelled.")
            return "soc"

        time.sleep(INTERVAL)

    log(
        "Timeout: Creator API did not become available "
        "after the mode switch."
    )

    return None


# ============================================================
# KLIPPERSCREEN WATCHDOG
# ============================================================

KS_CONF = os.path.join(os.path.expanduser("~"), "printer_data/config/KlipperScreen.conf")


def klipperscreen_watchdog():
    last_mode = None
    same = 0
    fails = 0
    tries = 0

    while True:
        time.sleep(5)

        try:
            # KlipperScreen non installato: non fare nulla
            if not os.path.isfile(KS_CONF) or subprocess.run(
                ["systemctl", "cat", "KlipperScreen.service"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            ).returncode != 0:
                last_mode, same, fails = None, 0, 0
                continue

            mode = get_mode(log_errors=False)
            same = same + 1 if mode == last_mode else 1
            last_mode = mode

            # modo sconosciuto o non ancora stabile
            if mode is None:
                fails = 0
                continue

            if mode == "soc":
                # The address, never the name: KlipperScreen cannot find opencreatorsoc.local without mDNS.
                # When the address changes, the file follows and KlipperScreen restarts.
                host, name = CREATOR_IP, "Creator 5 SOC"
                address = host
            else:
                host, name = "127.0.0.1", "Creator 5 Tunneled"
                address = host

            # se Moonraker non risponde, non toccare nulla
            try:
                urllib.request.urlopen(
                    "http://%s:7125/server/info" % address, timeout=5
                ).close()
            except OSError:
                fails = 0
                continue

            with open(KS_CONF, "r", encoding="utf-8") as f:
                conf = f.read()

            match = re.search(r"(?m)^moonraker_host[ \t]*[:=][ \t]*(\S+)", conf)
            if not match:
                raise ValueError("moonraker_host non trovato")

            changed = match.group(1) != host

            if not changed:
                if subprocess.run(
                    ["systemctl", "is-active", "--quiet", "KlipperScreen"]
                ).returncode != 0:
                    fails = 0
                    continue

                pids = subprocess.run(
                    ["pgrep", "-f", r"^[^ ]*python[0-9.]* [^ ]*KlipperScreen/screen\.py"],
                    capture_output=True, text=True
                ).stdout.split()

                links = subprocess.run(
                    ["ss", "-Htnp", "state", "established",
                     "dst", address, "dport", "=", ":7125"],
                    capture_output=True, text=True
                ).stdout

                if any("pid=%s," % pid in links for pid in pids):
                    fails = 0
                    tries = 0
                    continue

                fails += 1
                if fails < 4 or tries >= 10:
                    continue

                tries += 1
                log("KlipperScreen scollegato: tentativo %d di 10" % tries)

            else:
                tries = 0
                new = re.sub(
                    r"(?m)^(moonraker_host[ \t]*[:=][ \t]*)\S+",
                    r"\g<1>" + host, conf, count=1
                )
                new = re.sub(
                    r"(?m)^\[printer [^\]]*\]",
                    "[printer %s]" % name, new, count=1
                )
                with open(KS_CONF, "w", encoding="utf-8") as f:
                    f.write(new)

            fails = 0
            log("Riavvio KlipperScreen verso %s (%s)" %
                (host, "cambio modo" if changed else "scollegato"))

            subprocess.run(
                ["sudo", "-n", "/usr/bin/systemctl", "restart",
                 "--no-block", "KlipperScreen.service"],
                check=True, timeout=30
            )
            time.sleep(10)

        except Exception as exc:
            fails = 0
            log("Watchdog KlipperScreen: %s" % exc)
            time.sleep(30)


# ============================================================
# MAIN MONITOR
# ============================================================

def main():

    http_server = start_toolchanges_server()
    if re.fullmatch(r"[0-9.]+", CREATOR_IP or ""):
        apply_creator_ip(CREATOR_IP)

    threading.Thread(
        target=mdns_host_monitor,
        name="creator-mdns-monitor",
        daemon=True
    ).start()
    threading.Thread(target=names.serve, args=(log,), name="local-names", daemon=True).start()
    threading.Thread(target=local_names_monitor, name="local-names-equal", daemon=True).start()


####################################################
    temperature_thread = threading.Thread(
        target=send_radxa_temperature,
        name="radxa-temperature",
        daemon=True
    )
    temperature_thread.start()
    threading.Thread(target=klipperscreen_watchdog, daemon=True).start()

    log("Sending SoC temperature to Creator every second")

    try:
        previous = get_mode()

        log("Monitor started. Initial state: %s" % previous)

        while True:

            time.sleep(INTERVAL)

            current = get_mode()

            if current is None:
                continue

            if previous == "soc" and current == "tunneled":

                log("Transizione SoC -> Tunneled rilevata.")

                confirmed_mode = wait_for_mode_after_switch()

                if confirmed_mode == "tunneled":

                    restart_klipper()
                    previous = "tunneled"

                elif confirmed_mode == "soc":

                    previous = "soc"

                else:

                    previous = "soc"

            else:

                previous = current

    finally:

        http_server.shutdown()
        http_server.server_close()




# ============================================================
# FIRMWARE RES API EXTENSION
# ============================================================

class FirmwareResHandler(ToolchangesHandler):

    FIRMWARE_RES_PATH = "/api/firmware_res"
    FIRMWARE_RES_DIR = os.path.join(
        os.path.expanduser("~"),
        "printer_data/config/firmwareRes"
    )
    FIRMWARE_RES_FILES = ("extruder.json", "zoffset.json")
    MAX_FIRMWARE_RES_SIZE = 1024 * 1024

    def do_GET(self):

        if urlparse(self.path).path != self.FIRMWARE_RES_PATH:
            return super().do_GET()

        if not self.check_access():
            return

        import base64

        try:
            files = {}

            for filename in self.FIRMWARE_RES_FILES:
                filepath = os.path.join(self.FIRMWARE_RES_DIR, filename)

                if not os.path.isfile(filepath):
                    files[filename] = {"exists": False}
                    continue

                info = os.stat(filepath)

                if info.st_size > self.MAX_FIRMWARE_RES_SIZE:
                    raise ValueError("%s exceeds size limit" % filename)

                with open(filepath, "rb") as file:
                    content = file.read(self.MAX_FIRMWARE_RES_SIZE + 1)

                if len(content) > self.MAX_FIRMWARE_RES_SIZE:
                    raise ValueError("%s exceeds size limit" % filename)

                files[filename] = {
                    "exists": True,
                    "mtime_ns": info.st_mtime_ns,
                    "data": base64.b64encode(content).decode("ascii")
                }

            self.send_json(200, {
                "success": True,
                "files": files
            })

            log("Firmware calibration files sent to Creator")

        except Exception as exc:
            log("Error reading firmware calibration files: %s" % exc)
            self.send_json(500, {
                "success": False,
                "error": str(exc)
            })

    def do_POST(self):

        if urlparse(self.path).path != self.FIRMWARE_RES_PATH:
            return super().do_POST()

        if not self.check_access():
            return

        import base64

        temp_path = None

        try:
            length = int(self.headers.get("Content-Length", "0"))

            if length <= 0 or length > 2 * 1024 * 1024:
                raise ValueError("Invalid request size")

            raw = self.rfile.read(length)

            if len(raw) != length:
                raise ValueError("Incomplete transfer")

            payload = json.loads(raw.decode("utf-8"))

            filename = payload.get("filename")
            if filename not in self.FIRMWARE_RES_FILES:
                raise ValueError("Invalid calibration filename")

            mtime_ns = payload.get("mtime_ns")
            if type(mtime_ns) is not int or mtime_ns < 0:
                raise ValueError("Invalid mtime_ns")

            content = base64.b64decode(
                payload.get("data", ""),
                validate=True
            )

            if len(content) > self.MAX_FIRMWARE_RES_SIZE:
                raise ValueError("Calibration file exceeds size limit")

            os.makedirs(self.FIRMWARE_RES_DIR, exist_ok=True)

            destination = os.path.join(
                self.FIRMWARE_RES_DIR,
                filename
            )

            old_info = (
                os.stat(destination)
                if os.path.isfile(destination)
                else None
            )

            fd, temp_path = tempfile.mkstemp(
                prefix=".%s." % filename,
                suffix=".tmp",
                dir=self.FIRMWARE_RES_DIR
            )

            mode = stat.S_IMODE(old_info.st_mode) if old_info else 0o664
            os.fchmod(fd, mode)

            with os.fdopen(fd, "wb") as file:
                file.write(content)
                file.flush()
                os.fsync(file.fileno())

            if old_info and os.geteuid() == 0:
                os.chown(temp_path, old_info.st_uid, old_info.st_gid)

            atime_ns = old_info.st_atime_ns if old_info else mtime_ns
            os.utime(temp_path, ns=(atime_ns, mtime_ns))

            os.replace(temp_path, destination)
            temp_path = None

            dir_fd = os.open(self.FIRMWARE_RES_DIR, os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)

            log(
                "Firmware calibration file received: %s (%d bytes)" %
                (filename, len(content))
            )

            self.send_json(200, {
                "success": True,
                "filename": filename,
                "mtime_ns": mtime_ns,
                "size": len(content)
            })

        except Exception as exc:
            log("Error saving firmware calibration file: %s" % exc)
            self.send_json(400, {
                "success": False,
                "error": str(exc)
            })

        finally:
            if temp_path and os.path.exists(temp_path):
                os.unlink(temp_path)


# Extend the existing server without changing its original handlers.
# OpenCreator Dashboard is served by the same HTTP server and port.

import sys

from dashboard_server import DashboardHandler
import bridge
import networks
import oc_navi
import names


def detect_lan_networks():
    networks = []

    private_networks = (
        ipaddress.ip_network("10.0.0.0/8"),
        ipaddress.ip_network("172.16.0.0/12"),
        ipaddress.ip_network("192.168.0.0/16"),
    )

    excluded_prefixes = (
        "docker", "veth", "virbr", "tun", "tap",
        "wg", "tailscale", "zt", "ppp", "vpn",
    )

    try:
        interfaces = subprocess.check_output(
            ["ip", "-o", "-4", "addr", "show", "up"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=5,
        )

        for line in interfaces.splitlines():
            fields = line.split()
            if "inet" not in fields or len(fields) < 4:
                continue

            interface_name = fields[1].rstrip(":").split("@", 1)[0].lower()

            if interface_name == "lo" or interface_name.startswith(excluded_prefixes):
                continue

            address = ipaddress.ip_interface(
                fields[fields.index("inet") + 1]
            )

            if address.ip.is_loopback:
                continue

            if any(address.ip in network for network in private_networks):
                networks.append(address.network)

    except (OSError, subprocess.SubprocessError, ValueError, IndexError) as exc:
        log("Unable to detect LAN networks automatically: %s" % exc)

    result = tuple(dict.fromkeys(networks))
    log("Allowed LAN networks: %s" % (
        ", ".join(str(network) for network in result) or "none"
    ))
    return result


LAN_NETWORKS = list(dict.fromkeys(
    list(detect_lan_networks()) + [
        ipaddress.ip_network("10.0.0.0/8"),
        ipaddress.ip_network("172.16.0.0/12"),
        ipaddress.ip_network("192.168.0.0/16"),
    ] + (
        [ipaddress.ip_network("%s/24" % CREATOR_IP, strict=False)]
        if re.fullmatch(r"[0-9.]+", CREATOR_IP) else []
    )
))


class OpenCreatorHandler(FirmwareResHandler):

    def check_access(self):
        try:
            address = ipaddress.ip_address(self.client_address[0])
            allowed = (
                address.is_loopback
                or any(address in network for network in LAN_NETWORKS)
                or networks.allowed(self.client_address[0])
            )
        except ValueError:
            allowed = False

        if not allowed:
            self.send_json(403, networks.denied(self.client_address[0]))
            return False

        return True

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
        path = urlparse(self.path).path

        dashboard_routes = {
            "/", "/index.html", "/dashboard.js", "/dashboard.css",
            "/api/go-soc", "/api/sbc-plugins",
            "/api/sbc-plugins/job-status",
            "/api/synchronization", "/api/dashboard",
            "/api/plugin-links", "/api/oc-commands", "/api/creator-job",
            "/api/creator-plugins", "/api/happyscreen",
            "/api/networks"
        }

        if path in dashboard_routes or path.startswith("/assets/"):
            if not self.check_access():
                return
            return DashboardHandler.do_GET(self)

        return super().do_GET()

    def do_POST(self):
        path = urlparse(self.path).path

        if (
            path.startswith("/api/synchronization/")
            or path.startswith("/api/sbc-plugins/")
            or path in ("/api/screen/grumpy", "/api/screen/helix",
                        "/api/screen/happy", "/api/screen/remove-helix", "/api/screen/status", "/api/go-soc",
                        "/api/oc-commands/run", "/api/creator-job",
                        "/api/creator-job/input", "/api/oc-setup",
                        "/api/happyscreen", "/api/networks")
        ):
            if not self.check_access():
                return
            return DashboardHandler.do_POST(self)

        return super().do_POST()



# ============================================================
# OC-ZSAFE-HOME FLAG (zsafe_last_z.json)
# The Creator's api-server mirrors it at mode switch:
# GET (404 if absent), POST (write), DELETE (remove).
# ============================================================

class ZSafeHandler(OpenCreatorHandler):

    ZSAFE_PATH = "/api/zsafe"
    ZSAFE_FILE = os.path.join(
        os.path.expanduser("~"),
        "printer_data/config/zsafe_last_z.json"
    )
    ZSAFE_MAX = 256

    @staticmethod
    def _zsafe_parse(raw):
        data = json.loads(raw.decode("ascii"))
        z = float(data["z"])
        if not -50.0 < z < 1000.0:
            raise ValueError("z out of range")
        return z

    def do_GET(self):
        if urlparse(self.path).path != self.ZSAFE_PATH:
            return super().do_GET()
        if not self.check_access():
            return
        try:
            if not os.path.isfile(self.ZSAFE_FILE):
                self.send_json(404, {"success": False, "exists": False})
                return
            with open(self.ZSAFE_FILE, "rb") as f:
                raw = f.read(self.ZSAFE_MAX + 1)
            if len(raw) > self.ZSAFE_MAX:
                raise ValueError("zsafe file too large")
            self._zsafe_parse(raw)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            log("zsafe flag sent to Creator")
        except Exception as exc:
            log("Error reading zsafe flag: %s" % exc)
            self.send_json(500, {"success": False, "error": str(exc)})

    def do_POST(self):
        if urlparse(self.path).path != self.ZSAFE_PATH:
            return super().do_POST()
        if not self.check_access():
            return
        temp_path = None
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > self.ZSAFE_MAX:
                raise ValueError("Invalid request size")
            raw = self.rfile.read(length)
            z = self._zsafe_parse(raw)
            directory = os.path.dirname(self.ZSAFE_FILE)
            fd, temp_path = tempfile.mkstemp(prefix=".zsafe-", dir=directory)
            with os.fdopen(fd, "wb") as f:
                f.write(raw)
                f.flush()
                os.fsync(f.fileno())
            os.replace(temp_path, self.ZSAFE_FILE)
            temp_path = None
            log("zsafe flag received from Creator: Z=%.2f" % z)
            self.send_json(200, {"success": True, "z": z})
        except Exception as exc:
            log("Error saving zsafe flag: %s" % exc)
            self.send_json(400, {"success": False, "error": str(exc)})
        finally:
            if temp_path and os.path.exists(temp_path):
                os.unlink(temp_path)

    def do_DELETE(self):
        if urlparse(self.path).path != self.ZSAFE_PATH:
            self.send_json(404, {"success": False, "error": "Not found"})
            return
        if not self.check_access():
            return
        try:
            if os.path.exists(self.ZSAFE_FILE):
                os.remove(self.ZSAFE_FILE)
                log("zsafe flag removed (none on Creator)")
            self.send_json(200, {"success": True})
        except Exception as exc:
            log("Error removing zsafe flag: %s" % exc)
            self.send_json(500, {"success": False, "error": str(exc)})


# ============================================================
# BRIDGE: bacheca dati + comandi, specchio dell'api-server della Creator
# (backend/bridge.py). Cartelle: ~/printer_data/bridge/{data,cmd}
# ============================================================

class BridgeHandler(ZSafeHandler):

    def _read_limited(self, limit):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return None
        if length < 0 or length > limit:
            return None
        return self.rfile.read(length) if length else b""

    def _bridge(self, method):
        path = urlparse(self.path).path.rstrip("/") or "/"
        if not (path in ("/api/data", "/api/cmd")
                or path.startswith("/api/data/") or path.startswith("/api/cmd/")):
            return False
        if not self.check_access():
            return True
        try:
            result = bridge.handle(method, path, self.headers, self._read_limited,
                                   self.client_address[0])
        except Exception as exc:
            log("Bridge error on %s %s: %s" % (method, path, exc))
            result = (500, {"success": False, "error": "Bridge error"})
        if result is None:
            result = (404, {"success": False, "error": "Endpoint not found"})
        self.send_json(*result)
        if path.startswith("/api/cmd/"):
            log("Bridge cmd %s from %s -> rc=%s" % (
                path[9:], self.client_address[0], result[1].get("rc")))
        return True

    def do_GET(self):
        if not self._bridge("GET"):
            super().do_GET()

    def do_POST(self):
        if not self._bridge("POST"):
            super().do_POST()

    def do_DELETE(self):
        if not self._bridge("DELETE"):
            super().do_DELETE()


ToolchangesHandler = BridgeHandler


if __name__ == "__main__":
    main()

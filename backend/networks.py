"""Other networks that may use this server, besides the local ones: a VPN, another VLAN. One "address/bits" per line in
~/printer_data/mode-monitor-networks.txt, set in the Dashboard with the password. No restart needed. The API Server has the same."""
import ipaddress
import os
import re

MOST = 16
# whole networks only of these: private, and 100.64.0.0/10 (Tailscale). Of the others, at most 256 addresses
INSIDE = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10")]


def path():
    return os.environ.get("OC_NETWORKS_FILE") or os.path.expanduser("~/printer_data/mode-monitor-networks.txt")


def parse(text):
    """An IPv4Network, or ValueError with what is wrong."""
    shown = re.sub(r"[^0-9a-fA-F.:/]", "?", text)[:40]
    if not re.fullmatch(r"[0-9.]+(/[0-9]{1,2})?", text):
        raise ValueError("%s is not an IPv4 network like 10.8.0.0/24" % shown)
    try:
        net = ipaddress.IPv4Network(text, strict=False)
    except ValueError:
        raise ValueError("%s is not an IPv4 network like 10.8.0.0/24" % shown) from None
    if any(net.subnet_of(big) for big in INSIDE):
        return net
    if net.prefixlen < 24 or net.is_loopback or net.is_multicast or net.is_reserved or net.network_address.packed[0] == 0:
        raise ValueError("%s is too wide: that would open the SBC to the Internet" % shown)
    return net


def read():
    nets = []
    try:
        with open(path(), encoding="utf-8") as f:
            for line in f:
                try:
                    nets.append(parse(line.split("#")[0].strip()))
                except ValueError:
                    pass
    except (OSError, UnicodeDecodeError):
        pass
    return nets[:MOST]


def allowed(address):
    try:
        ip = ipaddress.IPv4Address(address)
    except ValueError:
        return False
    return any(ip in net for net in read())


def show(peer):
    return {"success": True, "you": peer, "networks": [str(n) for n in read()]}


def save(text):
    """All of them, separated by spaces, commas or new lines. ValueError if one is wrong: nothing changes."""
    if not isinstance(text, str):
        raise ValueError("The list of networks is missing")
    nets = list(dict.fromkeys(parse(x) for x in re.split(r"[\s,;]+", text) if x))
    if len(nets) > MOST:
        raise ValueError("At most %d networks" % MOST)
    temp = path() + ".tmp"
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write("".join("%s\n" % n for n in nets))
    os.replace(temp, path())


def denied(peer):
    return {"success": False, "error": "Access denied", "your_address": peer,
            "help": "This address is not on the local network. From a device that is, open this page and add its network under "
                    "Allowed networks."}

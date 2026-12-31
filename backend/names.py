"""opencreatorsbc.local, only while "local-names" is on (a tick in the Dashboard, the same on both machines).

The value on the board is "1 7" or "0 8": on or off, and how many times it was changed. The higher count wins: keep_equal() copies it
to the other machine, so a tick set while the printer was off gets there later.
On: this answers whoever asks the local network for the name of the SBC (mDNS), with the address of the network the question came
from, and the Mainsail menu uses the names. Off: nothing is open, and everything goes by IP. The API Server does the same (names.c)."""
import os
import re
import select
import socket
import struct
import time

import bridge

KEY = "local-names"
GROUP = socket.inet_aton("224.0.0.251")
PORT = int(os.environ.get("OC_MDNS_PORT") or 5353)
NAME = b"\x0eopencreatorsbc\x05local\x00"
IP_PKTINFO = 8


def value(answer):
    """(count, on) of an answer of the board; (0, False) if never set; None if that machine did not answer."""
    code, data = answer
    if code == 404:
        return 0, False
    if code != 200:
        return None
    m = re.fullmatch(r"([01]) ([0-9]{1,9})", str(data.get("value", "")).strip())
    return (int(m.group(2)), m.group(1) == "1") if m else (0, False)


def on():
    return (value(bridge.data_get(KEY)) or (0, False))[1]


def keep_equal(base):
    mine, there = value(bridge.data_get(KEY)), value(bridge.remote_get(KEY, base=base, timeout=4))
    if mine is None or there is None or mine == there:
        return False
    count, yes = there if there[0] >= mine[0] else mine         # changed on both at once: the one of the printer
    text = "%d %d" % (yes, count)
    if there[0] >= mine[0]:
        bridge.data_put(KEY, text)
    else:
        bridge.remote_put(KEY, text, base=base, timeout=4)
    return True


def reply(q, me, legacy):
    """The answer to a question, or None. legacy: a program without mDNS of its own, that wants its question back."""
    if len(q) < 12 or q[2] & 0xF8:
        return None                                             # an answer, or not a plain question
    at, a, other = 12, False, False
    for _ in range(min(struct.unpack("!H", q[4:6])[0], 63)):
        start = at
        pointer = False
        while at < len(q) and q[at] and not pointer:
            pointer = q[at] >= 0xC0
            at += 2 if pointer else q[at] + 1
        at += 0 if pointer else 1
        if at + 4 > len(q):
            break
        kind = struct.unpack("!H", q[at:at + 2])[0]
        if q[start:at].lower() == NAME:
            a, other = a or kind in (1, 255), other or kind not in (1, 255)
        at += 4
    if not a and not other:
        return None
    ttl = 10 if legacy else 60
    out = (q[:2] if legacy else b"\0\0") + struct.pack("!HHHHH", 0x8400, 1 if legacy else 0, 1, 0, 1 if a else 0)
    if legacy:
        out += NAME + struct.pack("!HH", 1 if a else 28, 1)
    if a:
        out += NAME + struct.pack("!HHIH", 1, 1, ttl, 4) + me
    # NSEC: there is only an IPv4. Without it the browser waits seconds for an IPv6
    return out + NAME + struct.pack("!HHIH", 47, 1, ttl, len(NAME) + 3) + NAME + b"\0\1\x40"


def listen():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)     # beside systemd-resolved or Avahi, if there is one
        s.setsockopt(socket.IPPROTO_IP, IP_PKTINFO, 1)
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
        s.setsockopt(socket.IPPROTO_IP, socket.IP_TTL, 255)
        s.bind(("", PORT))
        return s
    except OSError:
        s.close()
        raise


def join(s):
    """Every network card, again and again: one may come later. Already joined: an error that does not matter."""
    for index, name in socket.if_nameindex():
        if name != "lo":
            try:
                s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, struct.pack("=4s4si", GROUP, b"\0" * 4, index))
            except OSError:
                pass


def answer(s):
    q, extra, _, sender = s.recvmsg(1500, socket.CMSG_SPACE(12))
    for level, kind, data in extra:
        if level == socket.IPPROTO_IP and kind == IP_PKTINFO and len(data) >= 12:
            index, me, asked = struct.unpack("=i4s4s", data[:12])
            # only what was asked to the whole local network
            if asked != GROUP or me in (b"\0" * 4, GROUP):
                return
            legacy = sender[1] != PORT
            out = reply(q, me, legacy)
            if out:         # out of the same card, with that address
                s.sendmsg([out], [(socket.IPPROTO_IP, IP_PKTINFO, struct.pack("=i4s4s", index, me, b"\0" * 4))], 0,
                          sender if legacy else (socket.inet_ntoa(GROUP), PORT))
            return


def serve(log):
    """For ever: answers while it is on."""
    s, looked, joined, said = None, -9.0, 0.0, None
    while True:
        try:
            if s is None:
                time.sleep(3)
            elif select.select([s], [], [], 3)[0]:
                answer(s)
        except OSError as exc:
            if said != str(exc):
                said = str(exc)
                log("Local names: %s" % exc)
            time.sleep(1)
        now = time.monotonic()
        if now - looked < 3:
            continue
        looked = now
        try:
            yes = on()
            if yes and s is None:
                s, joined = listen(), 0.0
                log("Local names on: answering for opencreatorsbc.local")
            elif not yes and s is not None:
                s.close()
                s = None
                log("Local names off")
            if s is not None and (not joined or now - joined >= 30):
                join(s)
                joined = now
        except OSError as exc:
            if said != str(exc):
                said = str(exc)
                log("Local names: %s" % exc)

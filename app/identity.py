"""Who opened the site: LAN address, and the computer or Windows name when the network tells us."""

from __future__ import annotations

import getpass
import socket
import struct
import threading

_LOOPBACK = {"127.0.0.1", "::1", "localhost"}
_CACHE_TTL = 3600.0
_LOOKUP_WAIT = 0.45
_cache: dict[str, tuple[float, str, str]] = {}
_cache_guard = threading.Lock()


def normalize_ip(value: str) -> str:
    text = (value or "").strip()
    if text.startswith("::ffff:"):
        text = text[7:]
    return text[:64]


def is_loopback(ip: str) -> bool:
    return normalize_ip(ip).lower() in _LOOPBACK


def is_private(ip: str) -> bool:
    """Addresses that belong to a local network, where a name lookup is reasonable."""
    try:
        packed = socket.inet_aton(normalize_ip(ip))
    except OSError:
        return False
    number = struct.unpack("!I", packed)[0]
    if (number & 0xFF000000) == 0x0A000000:
        return True
    if (number & 0xFFF00000) == 0xAC100000:
        return True
    if (number & 0xFFFF0000) == 0xC0A80000:
        return True
    if (number & 0xFF000000) == 0x7F000000:
        return True
    return False


def describe(ip: str, now: float | None = None) -> tuple[str, str]:
    """Return (computer, user). The browser does not send either name."""
    import time

    host = normalize_ip(ip)
    if not host:
        return "", ""
    if is_loopback(host):
        return _clean(socket.gethostname()), _clean(getpass.getuser())
    moment = time.time() if now is None else now
    with _cache_guard:
        cached = _cache.get(host)
        if cached is not None and moment - cached[0] < _CACHE_TTL:
            return cached[1], cached[2]
    computer, user = _ignore_ourselves(*_lookup(host))
    with _cache_guard:
        _cache[host] = (moment, computer, user)
    return computer, user


def _ignore_ourselves(computer: str, user: str) -> tuple[str, str]:
    """A Docker gateway often answers with this server's own name. That is not the caller."""
    own = _clean(socket.gethostname())
    if not own or not computer:
        return computer, user
    folded = computer.upper()
    if folded == own.upper() or folded.startswith(own.upper() + "."):
        return "", ""
    return computer, user


def parse_netbios(packet: bytes) -> tuple[str, str]:
    """Computer name and logged-on user from a NetBIOS node-status answer."""
    if len(packet) < 12:
        return "", ""
    offset = _skip_name(packet, 12)
    if offset < 0 or offset + 4 > len(packet):
        return "", ""
    offset += 4  # question type and class
    offset = _skip_name(packet, offset)
    if offset < 0 or offset + 10 > len(packet):
        return "", ""
    offset += 8  # answer type, class, ttl
    length = struct.unpack_from(">H", packet, offset)[0]
    offset += 2
    data = packet[offset : offset + length]
    if len(data) < 1:
        return "", ""
    count = data[0]
    computer = ""
    user = ""
    cursor = 1
    for _ in range(count):
        if cursor + 18 > len(data):
            break
        raw = data[cursor : cursor + 16]
        flags = struct.unpack_from(">H", data, cursor + 16)[0]
        cursor += 18
        if flags & 0x8000:
            continue
        suffix = raw[15]
        name = _clean(raw[:15].decode("latin1", "replace"))
        if not name or name.startswith("\x00"):
            continue
        if suffix == 0x00 and not computer:
            computer = name
        elif suffix == 0x03 and not user and name != computer:
            user = name
    return computer, user


def _lookup(ip: str) -> tuple[str, str]:
    dns = _wait(lambda: _reverse(ip))
    nb_computer, nb_user = "", ""
    if is_private(ip):
        found = _wait(lambda: _netbios(ip))
        if isinstance(found, tuple) and len(found) == 2:
            nb_computer, nb_user = found
    computer = _clean(dns or "") or _clean(nb_computer)
    user = _clean(nb_user)
    if user.upper() == computer.upper():
        user = ""
    return computer, user


def _reverse(ip: str) -> str:
    try:
        name = socket.gethostbyaddr(ip)[0]
    except (socket.herror, socket.gaierror, OSError):
        return ""
    name = name.rstrip(".")
    if not name or name == ip:
        return ""
    return name


def _netbios(ip: str) -> tuple[str, str]:
    query = _netbios_query()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.settimeout(_LOOKUP_WAIT)
        sock.sendto(query, (ip, 137))
        packet, _address = sock.recvfrom(4096)
    except OSError:
        return "", ""
    finally:
        sock.close()
    return parse_netbios(packet)


def _netbios_query() -> bytes:
    # "*" plus spaces is the wildcard node-status name from RFC 1002.
    encoded = _encode_netbios_name("*", 0)
    header = struct.pack(">HHHHHH", 0x4E42, 0x0000, 1, 0, 0, 0)
    question = bytes([32]) + encoded + bytes([0]) + struct.pack(">HH", 0x0021, 0x0001)
    return header + question


def _encode_netbios_name(name: str, suffix: int) -> bytes:
    padded = name.upper().encode("ascii", "replace")[:15]
    padded = padded.ljust(15, b" ") + bytes([suffix & 0xFF])
    out = bytearray()
    for byte in padded:
        out.append((byte >> 4) + 0x41)
        out.append((byte & 0x0F) + 0x41)
    return bytes(out)


def _skip_name(packet: bytes, offset: int) -> int:
    if offset >= len(packet):
        return -1
    length = packet[offset]
    if length & 0xC0 == 0xC0:
        return offset + 2
    if offset + 1 + length >= len(packet):
        return -1
    return offset + 1 + length + 1


def _wait(fn):
    box: dict[str, object] = {}

    def run() -> None:
        try:
            box["value"] = fn()
        except Exception:
            box["value"] = None

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(_LOOKUP_WAIT)
    return box.get("value")


def _clean(value: str) -> str:
    text = "".join(ch for ch in (value or "") if ch.isprintable())
    return " ".join(text.split())[:80]

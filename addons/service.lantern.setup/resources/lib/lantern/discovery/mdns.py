"""One-shot multicast DNS service discovery (RFC 6762 section 5.1, RFC 6763).

The query goes out from an ordinary port, so responders answer by unicast. That needs no multicast reception, which
Android only grants to apps that hold a MulticastLock.
"""
import socket
import struct
import time
from collections import namedtuple

GROUP = ("224.0.0.251", 5353)
PTR, TXT, SRV, A = 12, 16, 33, 1
MAX_RECORDS = 200

Service = namedtuple("Service", "type instance host address port text")


def _name(labels):
    return b"".join(bytes([len(label)]) + label for label in (l.encode() for l in labels.split("."))) + b"\0"


def query(types):
    head = struct.pack(">HHHHHH", 0, 0, len(types), 0, 0, 0)
    return head + b"".join(_name(t) + struct.pack(">HH", PTR, 0x8001) for t in types)


def _read_name(data, at):
    labels, end, jumps = [], None, 0
    while True:
        size = data[at]
        if size & 0xC0 == 0xC0:
            end = at + 2 if end is None else end
            at = (size & 0x3F) << 8 | data[at + 1]
            jumps += 1
            if jumps > 20:
                raise ValueError("name loop")
        elif size & 0xC0:
            raise ValueError("label type")
        elif size == 0:
            return tuple(labels), at + 1 if end is None else end
        else:
            if at + 1 + size > len(data) or len(labels) > 30:
                raise ValueError("name length")
            labels.append(data[at + 1:at + 1 + size].decode("utf-8", "replace"))
            at += 1 + size


def parse(data):
    """[(name, type, value)] for the record types we use. Raises ValueError on damaged packets."""
    try:
        _, flags, questions, *counts = struct.unpack_from(">HHHHHH", data)
        if not flags & 0x8000:
            return []
        at, out = 12, []
        for _ in range(questions):
            at = _read_name(data, at)[1] + 4
        for _ in range(min(sum(counts), MAX_RECORDS)):
            name, at = _read_name(data, at)
            kind, _, _, size = struct.unpack_from(">HHIH", data, at)
            at += 10
            body = data[at:at + size]
            if len(body) != size:
                raise ValueError("record length")
            if kind == PTR:
                out.append((name, kind, _read_name(data, at)[0]))
            elif kind == SRV and size > 6:
                out.append((name, kind, (_read_name(data, at + 6)[0], struct.unpack_from(">H", data, at + 4)[0])))
            elif kind == A and size == 4:
                out.append((name, kind, socket.inet_ntoa(body)))
            elif kind == TXT:
                text, i = {}, 0
                while i < size:
                    key, _, value = body[i + 1:i + 1 + body[i]].partition(b"=")
                    text.setdefault(key.decode("ascii", "replace").lower(), value.decode("utf-8", "replace"))
                    i += 1 + body[i]
                out.append((name, kind, text))
            at += size
        return out
    except (IndexError, struct.error):
        raise ValueError("damaged packet") from None


def browse(types, address, seconds=3.0, stop=lambda: False, target=GROUP):
    """Services of the given types, for example ("_smb._tcp.local",)."""
    pointers, servers, hosts, texts, senders = {}, {}, {}, {}, {}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(address))
        sock.bind((address, 0))
        sock.settimeout(0.2)
        start = time.monotonic()
        sends = [0.0, 0.8, 1.8]
        while not stop() and time.monotonic() - start < seconds:
            if sends and time.monotonic() - start >= sends[0]:
                sends.pop(0)
                try:
                    sock.sendto(query(types), target)
                except OSError:
                    pass
            try:
                data, sender = sock.recvfrom(9000)
                records = parse(data)
            except (OSError, ValueError):
                continue
            for name, kind, value in records:
                key = tuple(label.lower() for label in name)
                if kind == PTR:
                    pointers.setdefault(value, ".".join(key))
                    senders.setdefault(value, sender[0])
                elif kind == SRV:
                    servers[key] = value
                elif kind == A:
                    hosts[key] = value
                elif kind == TXT:
                    texts[key] = value
    out = []
    for instance, kind in pointers.items():
        key = tuple(label.lower() for label in instance)
        if kind not in types or key not in servers:
            continue
        host, port = servers[key]
        address = hosts.get(tuple(label.lower() for label in host), senders[instance])
        out.append(Service(kind, instance[0], ".".join(host), address, port, texts.get(key, {})))
    return out

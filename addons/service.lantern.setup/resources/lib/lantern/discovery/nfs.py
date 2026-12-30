"""List the exports of an NFS server: ONC RPC over TCP (RFC 5531), portmapper, MOUNT version 3 (RFC 1813)."""
import os
import socket
import struct

PORTMAP, MOUNT = 100000, 100005
MAX_REPLY = 256 * 1024


def _receive(sock, count):
    data = b""
    while len(data) < count:
        part = sock.recv(count - len(data))
        if not part:
            raise OSError("closed")
        data += part
    return data


def _call(address, port, program, version, procedure, args, timeout):
    ident = int.from_bytes(os.urandom(4), "big")
    body = struct.pack(">10I", ident, 0, 2, program, version, procedure, 0, 0, 0, 0) + args
    with socket.create_connection((address, port), timeout) as sock:
        sock.settimeout(timeout)
        sock.sendall(struct.pack(">I", 0x80000000 | len(body)) + body)
        reply, last = b"", False
        while not last:
            mark = struct.unpack(">I", _receive(sock, 4))[0]
            last, size = bool(mark & 0x80000000), mark & 0x7FFFFFFF
            if len(reply) + size > MAX_REPLY:
                raise OSError("reply too large")
            reply += _receive(sock, size)
    xid, kind, state, _, verifier = struct.unpack_from(">5I", reply)
    at = 20 + (verifier + 3) // 4 * 4
    if (xid, kind, state) != (ident, 1, 0) or struct.unpack_from(">I", reply, at)[0] != 0:
        raise OSError("call refused")
    return reply[at + 4:]


def _text(data, at):
    size = struct.unpack_from(">I", data, at)[0]
    if size > 1024 or at + 4 + size > len(data):
        raise ValueError("length")
    return data[at + 4:at + 4 + size].decode("utf-8", "replace"), at + 4 + (size + 3) // 4 * 4


def exports(address, timeout=1.0, portmap=111):
    """Exported folders, or an empty list if the server does not tell (NFSv4 only servers do not)."""
    try:
        reply = _call(address, portmap, PORTMAP, 2, 3, struct.pack(">4I", MOUNT, 3, 6, 0), timeout)
        port = struct.unpack(">I", reply[:4])[0]
        if not 0 < port < 65536:
            return []
        data = _call(address, port, MOUNT, 3, 5, b"", timeout)
        out, at = [], 0
        while struct.unpack_from(">I", data, at)[0]:
            folder, at = _text(data, at + 4)
            while struct.unpack_from(">I", data, at)[0]:
                _, at = _text(data, at + 4)
            at += 4
            if folder.startswith("/") and folder.strip("/"):
                out.append(folder)
        return out
    except (OSError, ValueError, struct.error):
        return []

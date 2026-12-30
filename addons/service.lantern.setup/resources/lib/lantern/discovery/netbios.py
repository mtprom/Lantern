"""Ask a Windows or Samba host for its name (RFC 1002 node status request)."""
import os
import socket


def host_name(address, timeout=0.5, port=137):
    ident = os.urandom(2)
    wildcard = b"\x20" + b"CK" + b"A" * 30 + b"\0"
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(timeout)
            sock.connect((address, port))
            sock.send(ident + b"\0\0\0\1\0\0\0\0\0\0" + wildcard + b"\0\x21\0\1")
            data = sock.recv(2048)
        if data[:2] != ident:
            return None
        at = 12
        while data[at]:  # skip the name in the answer
            at += 1 + data[at]
        at += 1 + 10
        for i in range(data[at]):
            entry = data[at + 1 + i * 18:at + 19 + i * 18]
            if len(entry) == 18 and entry[15] in (0x00, 0x20) and not entry[16] & 0x80:
                return entry[:15].decode("ascii", "ignore").strip() or None
    except (OSError, IndexError):
        pass
    return None

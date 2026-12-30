"""Encryption of what the phone sends, with the standard library only.

Browsers disable WebCrypto on plain http pages, so page.html carries the same construction in JavaScript:
X25519 (RFC 7748) with fresh keys on both sides, then HMAC-SHA256 for key derivation, as the keystream in counter mode,
and as the tag (encrypt-then-MAC). Each message has its own keys. The secret shown on the TV goes into the key
derivation, so a wrong code simply fails the tag check and the code itself is never sent.

This defeats someone who only listens. It cannot stop someone who can alter traffic on the network, because they
could replace the page itself; see docs/PAIRING_SECURITY.md.
"""
import hashlib
import hmac
import os
import struct

_P = 2 ** 255 - 19
_LABEL = b"lantern-pair-v1"


def x25519(scalar, point):
    """RFC 7748 section 5. Not constant time: every key here is used for one pairing only."""
    k = int.from_bytes(scalar, "little") & ~7 & ((1 << 255) - 1) | 1 << 254
    x1 = int.from_bytes(point, "little") & ((1 << 255) - 1)
    x2, z2, x3, z3, swap = 1, 0, x1, 1, 0
    for t in range(254, -1, -1):
        bit = k >> t & 1
        if swap ^ bit:
            x2, x3, z2, z3 = x3, x2, z3, z2
        swap = bit
        a, b, c, d = x2 + z2, x2 - z2, x3 + z3, x3 - z3
        aa, bb, da, cb = a * a % _P, b * b % _P, d * a % _P, c * b % _P
        e = aa - bb
        x3, z3 = (da + cb) ** 2 % _P, x1 * (da - cb) ** 2 % _P
        x2, z2 = aa * bb % _P, e * (aa + 121665 * e) % _P
    if swap:
        x2, z2 = x3, z3
    return (x2 * pow(z2, _P - 2, _P) % _P).to_bytes(32, "little")


BASE = (9).to_bytes(32, "little")


def keypair():
    private = os.urandom(32)
    return private, x25519(private, BASE)


def _hmac(key, data):
    return hmac.new(key, data, hashlib.sha256).digest()


def _keys(shared, secret, salt, server_public, client_public):
    root = _hmac(salt, shared + secret)
    context = _LABEL + server_public + client_public
    return _hmac(root, context + b"\1"), _hmac(root, context + b"\2")


def _stream(key, data):
    pad = b"".join(_hmac(key, struct.pack(">I", i)) for i in range((len(data) + 31) // 32))
    return bytes(a ^ b for a, b in zip(data, pad))


def seal(server_public, secret, purpose, plain):
    """What the page does. Used by the tests and by nothing else in the add-on."""
    private, public = keypair()
    salt = os.urandom(16)
    enc, mac = _keys(x25519(private, server_public), secret, salt, server_public, public)
    body = _stream(enc, plain)
    return {"key": public, "salt": salt, "body": body, "tag": _hmac(mac, purpose + b"\0" + body)}


def unseal(private, server_public, secret, purpose, key, salt, body, tag):
    """The plain text, or None if the secret is wrong or the message was altered."""
    if len(key) != 32 or len(salt) != 16 or len(tag) != 32:
        return None
    shared = x25519(private, key)
    if shared == bytes(32):
        return None
    enc, mac = _keys(shared, secret, salt, server_public, key)
    if not hmac.compare_digest(_hmac(mac, purpose + b"\0" + body), tag):
        return None
    return _stream(enc, body)

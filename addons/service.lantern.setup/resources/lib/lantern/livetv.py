"""Hands a playlist address to the Live TV add-on, which reads it from its own data folder (store.py there)."""
import http.client
import json
import ssl
import urllib.error
import urllib.request

from .apply import ApplyError

NAME = "Live TV playlist"
FILE = "addon_data/plugin.video.lantern.tv/playlist.json"
MARKS = (b"#EXTM3U", b"#EXTINF")


def problem(address, agent, timeout=10):
    """None if a playlist is there, else unreachable, login, tls or playlist (something else is there, or nothing). Never logs the address."""
    asked = urllib.request.Request(address, headers={"User-Agent": agent, "Accept-Encoding": "identity"})
    try:
        with urllib.request.urlopen(asked, timeout=timeout) as reply:
            start = reply.read(4096)
    except urllib.error.HTTPError as err:
        err.close()
        return "login" if err.code in (401, 403) else "playlist"
    except (OSError, http.client.HTTPException, ValueError) as err:
        return "tls" if isinstance(getattr(err, "reason", err), ssl.SSLError) else "unreachable"
    return None if start.startswith(b"\x1f\x8b") or any(mark in start.upper() for mark in MARKS) else "playlist"


def check(address, agent):
    kind = problem(address, agent)
    if kind:
        raise ApplyError("could not open the Live TV playlist (%s)" % kind, [(NAME, kind)])


def save(address, port):
    """Returns a function that puts back what was there."""
    before = port.read_userdata(FILE)
    port.write_userdata(FILE, json.dumps({"version": 1, "address": address}).encode())
    return lambda: port.write_userdata(FILE, before)

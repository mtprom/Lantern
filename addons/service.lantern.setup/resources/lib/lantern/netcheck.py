"""Find out why a source cannot be opened. Kodi's file layer only says that it failed."""
import base64
import http.client
import socket
import ssl

from .profile import split_url

PORTS = {"smb": 445, "nfs": 2049, "http": 80, "dav": 80, "https": 443, "davs": 443}


def reachable(url, timeout=3.0):
    parts = split_url(url)
    try:
        socket.create_connection((parts.host, parts.port or PORTS[parts.scheme]), timeout).close()
        return True
    except (OSError, UnicodeError):
        return False


def http_status(url, username="", password="", timeout=6.0):
    """Status code of the folder, or "tls" / "unreachable". Redirects are not followed, so the login goes nowhere else."""
    parts = split_url(url)
    port = parts.port or PORTS[parts.scheme]
    if parts.scheme in ("https", "davs"):
        conn = http.client.HTTPSConnection(parts.host, port, timeout=timeout, context=ssl.create_default_context())
    else:
        conn = http.client.HTTPConnection(parts.host, port, timeout=timeout)
    headers = {"User-Agent": "Lantern", "Connection": "close"}
    if username:
        token = base64.b64encode(("%s:%s" % (username, password)).encode()).decode()
        headers["Authorization"] = "Basic " + token
    method = "GET"
    if parts.scheme in ("dav", "davs"):
        method, headers["Depth"] = "PROPFIND", "0"
    try:
        conn.request(method, parts.path, headers=headers)
        return conn.getresponse().status
    except ssl.SSLError:
        return "tls"
    except (OSError, http.client.HTTPException, UnicodeError):
        return "unreachable"
    finally:
        conn.close()


def explain(url, username="", password=""):
    """One of unreachable, login, notfound, tls, other, or None when the folder answers normally."""
    scheme = split_url(url).scheme
    if scheme in ("smb", "nfs"):
        return "other" if reachable(url) else "unreachable"
    status = http_status(url, username, password)
    if isinstance(status, str):
        return status
    if status in (401, 403):
        return "login"
    if status in (404, 410):
        return "notfound"
    return None if 200 <= status < 300 else "other"

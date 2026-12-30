"""Open a playlist, on the web or in a file, with limits on its size and on the time it may take.

Errors carry a kind, never an address: unreachable, login, notfound, tls, playlist, big or other.
"""
import base64
import gzip
import http.client
import io
import ssl
import time
import urllib.error
import urllib.request
import zlib
from urllib.parse import unquote_to_bytes, urlsplit

MAX_BYTES = 64 * 1024 * 1024
TIMEOUT = 10    # seconds without any data
DEADLINE = 90   # seconds for the whole playlist
BLOCK = 64 * 1024
HLS = "application/vnd.apple.mpegurl"  # with this Kodi leaves the address to ffmpeg


class FetchError(Exception):
    def __init__(self, kind):
        super().__init__(kind)
        self.kind = kind


class _WebOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.lower().startswith(("http://", "https://")):
            raise FetchError("other")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class Limited(io.RawIOBase):
    """Reads through read(size) until too much data or time has gone by."""

    def __init__(self, read, limit=None, stopped=lambda: False):
        super().__init__()
        self._read, self._left, self._stopped = read, MAX_BYTES if limit is None else limit, stopped
        self._end = time.monotonic() + DEADLINE

    def readable(self):
        return True

    def readinto(self, buffer):
        if self._stopped() or time.monotonic() > self._end:
            raise FetchError("unreachable")
        data = self._read(min(len(buffer), BLOCK))
        self._left -= len(data)
        if self._left < 0:
            raise FetchError("big")
        buffer[:len(data)] = data
        return len(data)


def _kind(err):
    """What to tell the person. The text of these errors can hold the address, so it is never passed on."""
    if isinstance(err, urllib.error.HTTPError):
        return {401: "login", 403: "login", 404: "notfound", 410: "notfound"}.get(err.code, "other")
    if isinstance(getattr(err, "reason", err), ssl.SSLError):
        return "tls"
    if isinstance(err, (gzip.BadGzipFile, zlib.error)):
        return "playlist"
    return "unreachable" if isinstance(err, OSError) else "other"


def request(address, agent, headers=(), timeout=TIMEOUT):
    """An open response. Raises FetchError."""
    try:
        send = {"User-Agent": agent, "Accept-Encoding": "identity"}
        parts = urlsplit(address)
        login, at, host = parts.netloc.rpartition("@")
        if at:  # Kodi understands a login in the address, urllib does not
            address = parts._replace(netloc=host).geturl()
            send["Authorization"] = "Basic " + base64.b64encode(unquote_to_bytes(login)).decode()
        asked = urllib.request.Request(address, headers={**send, **dict(headers)})
        return urllib.request.build_opener(_WebOnly).open(asked, timeout=timeout)
    except (OSError, http.client.HTTPException, ValueError) as err:
        if isinstance(err, urllib.error.HTTPError):
            err.close()
        raise FetchError(_kind(err)) from None


def read(source, use, length_left=lambda: 0, stopped=lambda: False):
    """use(binary file) on the content of an object with read(size). Unpacks gzip."""
    try:
        stream = io.BufferedReader(Limited(source.read, stopped=stopped), BLOCK)
        if stream.peek(2)[:2] == b"\x1f\x8b":
            stream = io.BufferedReader(Limited(gzip.GzipFile(fileobj=stream).read, stopped=stopped), BLOCK)
        result = use(stream)
        if length_left():  # the connection ended early; half a list must not replace a whole one
            raise FetchError("unreachable")
        return result
    except (OSError, EOFError, http.client.HTTPException, zlib.error) as err:
        raise FetchError("unreachable" if isinstance(err, EOFError) else _kind(err)) from None


def web(address, agent, use, stopped=lambda: False):
    """use(binary file, address after redirects)"""
    with request(address, agent) as response:
        return read(response, lambda stream: use(stream, response.geturl()), lambda: response.length, stopped)


def content_type(address, headers, agent):
    """Ask a channel's server what it sends. Raises FetchError, so that Kodi never logs the address of a dead channel."""
    with request(address, agent, headers) as response:
        kind = response.headers.get_content_type().lower()
        try:
            start = response.read(16)
        except (OSError, http.client.HTTPException) as err:
            raise FetchError(_kind(err)) from None
    if start.lstrip(b"\xef\xbb\xbf\r\n ").startswith(b"#EXTM3U") or "mpegurl" in kind:
        return HLS
    return "video/mp2t" if start.startswith(b"G") else kind

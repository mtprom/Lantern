"""HTTP directory listing and WebDAV server with optional basic auth, byte ranges and a request log."""
import base64
import html
import re
import threading
import time
from email.utils import formatdate
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        pass  # Kodi resets idle and seeking connections


class MediaWebServer:
    def __init__(self, root, host="127.0.0.1", dav=False, username=None, password=None, delay=0):
        self.root, self.host = Path(root).resolve(), host
        self.dav = dav
        self.expected = None
        if username is not None:
            token = base64.b64encode(f"{username}:{password}".encode()).decode()
            self.expected = f"Basic {token}"
        self.delay = delay
        self.requests = []  # (method, path, status)
        owner = self

        class Handler(_Handler):
            server_owner = owner

        self._httpd = _Server((host, 0), Handler)
        self.port = self._httpd.server_address[1]
        self._thread = threading.Thread(target=self._httpd.serve_forever, args=(0.05,), daemon=True)
        self._thread.start()

    def url(self, path=""):
        return f"{'dav' if self.dav else 'http'}://{self.host}:{self.port}/{path}"

    def stop(self):
        self._httpd.shutdown()
        self._httpd.server_close()


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_owner = None

    def log_message(self, *args):
        pass

    def _reply(self, status, body=b"", headers=()):
        self.server_owner.requests.append((self.command, unquote(self.path), status))
        self.send_response(status)
        for key, value in headers:
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _target(self):
        """Resolved path, or None after an error reply was sent."""
        owner = self.server_owner
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        time.sleep(owner.delay)
        if owner.expected and self.headers.get("Authorization") != owner.expected:
            self._reply(401, headers=[("WWW-Authenticate", 'Basic realm="media"')])
            return None
        target = (owner.root / unquote(urlsplit(self.path).path).lstrip("/")).resolve()
        if not target.is_relative_to(owner.root) or not target.exists():
            self._reply(404)
            return None
        return target

    def do_OPTIONS(self):
        if self._target():
            allow = "OPTIONS, GET, HEAD" + (", PROPFIND" if self.server_owner.dav else "")
            self._reply(200, headers=[("Allow", allow), ("DAV", "1")] if self.server_owner.dav
                        else [("Allow", allow)])

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        target = self._target()
        if target is None:
            return
        if target.is_dir():
            rows = "".join(
                f'<a href="{quote(p.name)}{"/" * p.is_dir()}">{html.escape(p.name)}{"/" * p.is_dir()}</a>\n'
                for p in sorted(target.iterdir()))
            page = f'<html><head><title>Index</title></head><body><pre><a href="../">../</a>\n{rows}</pre></body></html>'
            self._reply(200, page.encode(), [("Content-Type", "text/html; charset=utf-8")])
            return
        self._send_file(target)

    def _send_file(self, target):
        size = target.stat().st_size
        start, end, status = 0, size - 1, 200
        match = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", ""))
        if match and any(match.groups()):
            first, last = match.groups()
            if first:
                start, end = int(first), min(int(last or end), end)
            else:
                start = max(0, size - int(last))
            status = 206
            if start >= size:
                self._reply(416, headers=[("Content-Range", f"bytes */{size}")])
                return
        self.server_owner.requests.append((self.command, unquote(self.path), status))
        self.send_response(status)
        self.send_header("Content-Type", "video/x-matroska" if target.suffix == ".mkv" else "text/xml")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Last-Modified", formatdate(target.stat().st_mtime, usegmt=True))
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Content-Length", str(end - start + 1))
        self.end_headers()
        if self.command == "HEAD":
            return
        with target.open("rb") as source:
            source.seek(start)
            left = end - start + 1
            while left > 0:
                block = source.read(min(65536, left))
                try:
                    self.wfile.write(block)
                except OSError:  # Kodi drops the connection when it seeks
                    self.close_connection = True
                    return
                left -= len(block)

    def do_PROPFIND(self):
        if not self.server_owner.dav:
            self._reply(405)
            return
        target = self._target()
        if target is None:
            return
        members = [target]
        if target.is_dir() and self.headers.get("Depth", "1") != "0":
            members += sorted(target.iterdir())
        parts = ['<?xml version="1.0" encoding="utf-8"?>\n<D:multistatus xmlns:D="DAV:">']
        for path in members:
            relative = path.relative_to(self.server_owner.root).as_posix()
            href = "/" if relative == "." else "/" + quote(relative) + "/" * path.is_dir()
            kind = "<D:resourcetype><D:collection/></D:resourcetype>" if path.is_dir() else (
                f"<D:resourcetype/><D:getcontentlength>{path.stat().st_size}</D:getcontentlength>")
            parts.append(
                f"<D:response><D:href>{href}</D:href><D:propstat><D:prop>"
                f"<D:displayname>{html.escape(path.name)}</D:displayname>{kind}"
                f"<D:getlastmodified>{formatdate(path.stat().st_mtime, usegmt=True)}</D:getlastmodified>"
                "</D:prop><D:status>HTTP/1.1 200 OK</D:status></D:propstat></D:response>")
        parts.append("</D:multistatus>")
        self._reply(207, "".join(parts).encode(), [("Content-Type", 'application/xml; charset="utf-8"')])

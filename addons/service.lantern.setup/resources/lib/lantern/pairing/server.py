"""The short-lived web server a phone uses to send a profile to the TV."""
import base64
import hashlib
import ipaddress
import json
import os
import re
import secrets
import socket
import socketserver
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from .. import profile
from . import crypto

ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I/L
MAX_BODY = 32 * 1024
MAX_FAILURES = 5
MAX_CONNECTIONS = 12
LIFETIME = 15 * 60
LINGER = 60  # seconds the result of an accepted profile stays available to a phone that has not confirmed it
SOCKET_TIMEOUT = 5
REQUEST_DEADLINE = 15
PURPOSES = ("found", "test", "apply")


def local_address():
    """The address other devices on the network reach us at, or None. Sends nothing: a UDP connect only picks a route."""
    for target in ("192.0.2.1", "224.0.0.251"):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.connect((target, 9))
                address = sock.getsockname()[0]
        except OSError:
            continue
        ip = ipaddress.ip_address(address)
        if not (ip.is_loopback or ip.is_unspecified or ip.is_global):
            return address
    return None


def _unb64(text):
    if not isinstance(text, str) or not re.match(r"[A-Za-z0-9_\-]*\Z", text):
        raise ValueError("base64")
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _load_page():
    with open(os.path.join(os.path.dirname(__file__), "page.html"), encoding="utf-8") as source:
        page = source.read()

    def digest(tag):
        inner = re.search(r"<%s>(.*?)</%s>" % (tag, tag), page, re.S).group(1)
        return "'sha256-%s'" % base64.b64encode(hashlib.sha256(inner.encode()).digest()).decode()
    policy = ("default-src 'none'; script-src %s; style-src %s; connect-src 'self'; base-uri 'none'; form-action 'none'; "
              "frame-ancestors 'none'" % (digest("script"), digest("style")))
    return page.encode(), policy


class _Http(ThreadingHTTPServer):
    daemon_threads = True
    block_on_close = False
    allow_reuse_address = False
    request_queue_size = 16

    def __init__(self, address, pairing):
        self.pairing = pairing
        self.slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
        super().__init__(address, _Handler)

    def server_bind(self):
        # HTTPServer.server_bind also looks up our own name in DNS, which can block for many seconds.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    def verify_request(self, request, client_address):
        return not ipaddress.ip_address(client_address[0]).is_global

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        # A client that sends one byte at a time resets the socket timeout, so there is an overall limit too.
        timer = threading.Timer(REQUEST_DEADLINE, _cut, (request,))
        timer.daemon = True
        timer.start()
        try:
            super().process_request_thread(request, client_address)
        finally:
            timer.cancel()
            self.slots.release()

    def handle_error(self, request, client_address):
        pass  # broken connections are normal; never print a traceback that could hold request data


def _cut(sock):
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass


class _Handler(BaseHTTPRequestHandler):
    server_version = "Lantern"
    sys_version = ""
    timeout = SOCKET_TIMEOUT

    def log_message(self, *args):
        pass

    def _send(self, status, body=b"", kind="application/json", policy="default-src 'none'"):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.send_response(status)
        for name, value in (
                ("Content-Type", kind + "; charset=utf-8"), ("Content-Length", str(len(body))),
                ("Cache-Control", "no-store"), ("Content-Security-Policy", policy), ("Connection", "close"),
                ("X-Content-Type-Options", "nosniff"), ("X-Frame-Options", "DENY"), ("Referrer-Policy", "no-referrer"),
                ("Cross-Origin-Resource-Policy", "same-origin")):
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _refuse(self, status, problem):
        self._send(status, {"error": problem})

    def _host_ok(self):
        """A page on another site can point its own name at this address (DNS rebinding); its Host gives it away."""
        if self.headers.get_all("Host") == [self.server.pairing.authority]:
            return True
        self._refuse(421, "host")
        return False

    def do_GET(self):
        if not self._host_ok():
            return
        path = urlsplit(self.path)
        pairing = self.server.pairing
        if pairing.accepted and path.path != "/api/job":
            self._refuse(410, "finished")
        elif path.path == "/":
            self._send(200, pairing.page, "text/html", pairing.policy)
        elif self.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin":
            self._refuse(403, "origin")
        elif path.path == "/api/hello":
            self._send(200, {"key": _b64(pairing.public), "name": pairing.name})
        elif path.path == "/api/job":
            query = parse_qs(path.query)
            reply = pairing.job_result(query.get("id", [""])[0])
            if reply is None:
                self._refuse(404, "job")
            else:
                self._send(200, reply)
                if "seen" in query:
                    pairing.delivered()
        else:
            self._refuse(404, "path")

    do_HEAD = do_GET

    def do_POST(self):
        if not self._host_ok():
            return
        pairing = self.server.pairing
        purpose = self.path[len("/api/"):] if self.path.startswith("/api/") else ""
        if purpose not in PURPOSES:
            return self._refuse(404, "path")
        if self.headers.get_all("Origin") != ["http://" + pairing.authority]:
            return self._refuse(403, "origin")
        if self.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin":
            return self._refuse(403, "origin")
        if self.headers.get_content_type() != "application/json":
            return self._refuse(415, "type")
        length = self.headers.get("Content-Length", "")
        if self.headers.get("Transfer-Encoding") or not re.match(r"[0-9]{1,8}\Z", length):
            return self._refuse(411, "length")
        if int(length) > MAX_BODY:
            return self._refuse(413, "size")
        body = self.rfile.read(int(length))
        if len(body) != int(length):
            return None
        status, reply = pairing.submit(purpose, body)
        return self._send(status, reply)


class PairingServer:
    """callbacks: found() -> list, test(request dict) -> dict, apply(Profile) -> dict with "ok".

    Callbacks run one at a time on a worker thread. on_end(reason) is called once with success, locked or timeout.

    After an apply that worked, the server answers one question only: the result of that job. It ends when the phone
    confirms that it has the result, or after LINGER seconds.
    """

    def __init__(self, address, callbacks, on_end=lambda reason: None, name="Lantern", port=0, lifetime=LIFETIME,
                 clock=time.monotonic):
        self.callbacks, self.on_end, self.name = callbacks, on_end, name
        self.private, self.public = crypto.keypair()
        self.token = secrets.token_bytes(16)
        self.code = "".join(secrets.choice(ALPHABET) for _ in range(6))
        self.page, self.policy = _load_page()
        self._lock = threading.Lock()
        self._seen, self._failures = set(), 0
        self._job, self._job_id, self._busy = None, None, False
        self._job_box = self._job_purpose = None      # the request that started the job
        self._closing = False     # nobody looks at the setup screen any more; only the running apply is still of interest
        self.accepted = False     # a profile was applied
        self._ended = None
        self._clock, self._expires = clock, clock() + lifetime
        self._http = _Http((address, port), self)
        self.authority = "%s:%d" % (address, self._http.server_address[1])
        self._wake = threading.Event()

    @property
    def url(self):
        return "http://%s/" % self.authority

    @property
    def qr_url(self):
        """The secret is in the fragment, which browsers never send."""
        return self.url + "#" + _b64(self.token)

    @property
    def is_open(self):
        return self._http is not None

    def start(self):
        threading.Thread(target=self._http.serve_forever, args=(0.2,), name="lantern-pairing", daemon=True).start()
        threading.Thread(target=self._watch, name="lantern-pairing-clock", daemon=True).start()

    def _watch(self):
        while not self._wake.wait(1.0):
            if self._clock() >= self._expires and not self._busy:
                self._end("success" if self.accepted else "timeout")

    def _end(self, reason):
        with self._lock:
            if self._ended:
                return
            self._ended = reason
        self.stop()
        self.on_end(reason)

    def finish(self):
        """The setup screen has closed. The phone may still be waiting to hear about the profile it sent."""
        with self._lock:
            self._closing = True
            waiting = self.accepted or self._busy and self._job_purpose == "apply"
        if not waiting:
            self.stop()

    def stop(self):
        self._wake.set()
        with self._lock:
            self._ended = self._ended or "stopped"
            http, self._http = self._http, None
        if http:
            # shutdown() waits for the accept loop, so it runs aside: stop() may be called from a request.
            threading.Thread(target=self._close, args=(http,), daemon=True).start()

    @staticmethod
    def _close(http):
        http.shutdown()
        http.server_close()

    # Requests

    def submit(self, purpose, body):
        try:
            box = json.loads(body)
            via = box["via"]
            key, salt, sealed, tag = (_unb64(box[k]) for k in ("key", "salt", "body", "tag"))
            secret = {"qr": b"qr" + self.token, "code": b"code" + self.code.encode()}[via]
        except (ValueError, KeyError, TypeError, RecursionError):
            return 400, {"error": "format"}
        box_id = hashlib.sha256(purpose.encode() + b"\0" + key + salt + sealed + tag).digest()
        with self._lock:
            if box_id == self._job_box:
                return 202, {"job": self._job_id}  # the phone did not get the answer and asks again
            if self.accepted or self._closing:
                return 403, {"error": "finished"}
            if self._ended or self._failures >= MAX_FAILURES:
                return 403, {"error": "locked"}
            if (key, salt) in self._seen:
                return 409, {"error": "replay"}
            plain = crypto.unseal(self.private, self.public, secret, purpose.encode(), key, salt, sealed, tag)
            if plain is None:
                self._failures += 1
                left = MAX_FAILURES - self._failures
            else:
                left = None
                self._seen.add((key, salt))
        if left == 0:
            threading.Timer(1.0, self._end, ("locked",)).start()
            return 403, {"error": "locked"}
        if left is not None:
            return 403, {"error": "code", "left": left}
        try:
            if purpose == "apply":
                job = (self.callbacks.apply, profile.parse(plain))
            elif purpose == "test":
                job = (self.callbacks.test, _test_request(plain))
            else:
                job = (self.callbacks.found,)
        except profile.ProfileError as err:
            return 422, {"error": "invalid", "message": str(err)}
        with self._lock:
            if self._busy:
                return 429, {"error": "busy"}
            self._busy, self._job, self._job_id = True, None, secrets.token_urlsafe(16)
            self._job_box, self._job_purpose = box_id, purpose
            job_id = self._job_id
        threading.Thread(target=self._run, args=(purpose, job), name="lantern-pairing-job", daemon=True).start()
        return 202, {"job": job_id}

    def _run(self, purpose, job):
        try:
            result = job[0](*job[1:])
            reply = {"done": True, "found": result} if purpose == "found" else dict(result, done=True)
        except Exception:  # the callback logs; the phone only needs to know that it failed
            reply = {"done": True, "ok": False, "problem": "other"}
        reply["purpose"] = purpose
        with self._lock:
            self._job, self._busy = reply, False
            if purpose == "apply" and reply.get("ok"):
                self.accepted, self._expires = True, self._clock() + LINGER
            stop = self._closing and not self.accepted
        if stop:
            self.stop()

    def job_result(self, job_id):
        with self._lock:
            if not self._job_id or not secrets.compare_digest(job_id.encode(), self._job_id.encode()):
                return None
            return self._job or {"done": False}

    def delivered(self):
        """The phone says that it has the result."""
        if self.accepted:
            timer = threading.Timer(0.3, self._end, ("success",))
            timer.daemon = True
            timer.start()


def _test_request(plain):
    """{"url", "username", "password"}; unlike in a profile the URL may be an SMB or NFS server without a folder."""
    try:
        request = json.loads(plain)
        url, username, password = request["url"], request.get("username", ""), request.get("password", "")
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise profile.ProfileError("the request is not valid") from None
    bare = isinstance(url, str) and re.match(r"(?i)(smb|nfs)://[^/]+/?\Z", url)
    source = {"name": "x", "url": url.rstrip("/") + "/x/" if bare else url, "content": "mixed", "username": username,
              "password": password}
    checked = profile.validate({"version": 1, "sources": [source]}).sources[0]
    return {"url": checked.url[:-2] if bare else checked.url, "bare": bool(bare), "username": checked.username,
            "password": checked.password}

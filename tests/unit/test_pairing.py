import http.client
import json
import re
import shutil
import socket
import subprocess
import threading
import time

import pytest
from conftest import ADDON
from lantern.pairing import crypto, server

PAGE = ADDON / "resources/lib/lantern/pairing/page.html"
SOURCE = {"version": 1, "sources": [{"name": "Films", "url": "smb://nas/films/", "content": "movies",
                                     "username": "u", "password": "s3cret-é"}]}


class Callbacks:
    def __init__(self):
        self.applied, self.tested, self.ok = [], [], True

    def found(self):
        return [{"label": "films on nas", "url": "smb://nas/films/", "login": True}]

    def test(self, request):
        self.tested.append(request)
        return {"ok": True, "folders": ["films"], "choose": request["bare"]}

    def apply(self, prof):
        self.applied.append(prof)
        return {"ok": self.ok, "problem": None if self.ok else "login"}


@pytest.fixture
def pair():
    ended = []
    srv = server.PairingServer("127.0.0.1", Callbacks(), ended.append)
    srv.ended = ended
    srv.start()
    yield srv
    srv.stop()


def request(srv, method, path, body=None, headers=None, drop=()):
    host, port = srv.authority.split(":")
    conn = http.client.HTTPConnection(host, int(port), timeout=5)
    send = {"Host": srv.authority}
    if method == "POST":
        send.update({"Origin": "http://" + srv.authority, "Content-Type": "application/json"})
    send.update(headers or {})
    conn.putrequest(method, path, skip_host=True)
    data = body if isinstance(body, bytes) else json.dumps(body).encode() if body is not None else b""
    if method == "POST":
        send.setdefault("Content-Length", str(len(data)))
    for key, value in send.items():
        if key not in drop:
            conn.putheader(key, value)
    conn.endheaders(data)
    reply = conn.getresponse()
    out = reply.read()
    conn.close()
    return reply, out


def sealed(srv, purpose, data, via="qr", secret=None, signed_for=None):
    secret = secret or (b"qr" + srv.token if via == "qr" else b"code" + srv.code.encode())
    box = crypto.seal(srv.public, secret, (signed_for or purpose).encode(), json.dumps(data).encode())
    return {**{k: server._b64(v) for k, v in box.items()}, "via": via}


def call(srv, purpose, data, **kw):
    reply, out = request(srv, "POST", "/api/" + purpose, sealed(srv, purpose, data, **kw))
    out = json.loads(out)
    if reply.status != 202:
        return reply.status, out
    for _ in range(100):
        _, text = request(srv, "GET", "/api/job?id=" + out["job"])
        result = json.loads(text)
        if result["done"]:
            return 200, result
        time.sleep(0.01)
    raise AssertionError("job never finished")


def wait_for(check, seconds=5):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.02)
    return False


def test_x25519_rfc7748_vectors():
    def h(text):
        return bytes.fromhex(text)
    assert crypto.x25519(h("a546e36bf0527c9d3b16154b82465edd62144c0ac1fc5a18506a2244ba449ac4"),
                         h("e6db6867583030db3594c1a424b15f7c726624ec26b3353b10a903a6d0ab1c4c")) == \
        h("c3da55379de9c6908e94ea4df28d084f32eccf03491c71f754b4075577a28552")
    k = u = crypto.BASE
    for _ in range(1000):
        k, u = crypto.x25519(k, u), k
    assert k == h("684cf59ba83309552800ef566f2f4d3c1c3887c49360e3875f2eb94d99532c51")


def test_page_script_agrees_with_python():
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    script = re.search(r"<script>(.*?)</script>", PAGE.read_text(), re.S).group(1)
    private, public = crypto.keypair()
    text = "pässword \U0001f600 " * 20
    program = script + """
const c=LanternCrypto,i=JSON.parse(require('fs').readFileSync(0)),out=[];
for(const n of [0,1,55,56,63,64,65,200])out.push(Buffer.from(c.sha256(new Uint8Array(n).fill(7))).toString('hex'));
console.log(JSON.stringify({hashes:out,boxes:[1,2,3].map(()=>c.seal(c.unb64(i.pub),c.utf8('codeABC234'),'test',i.text))}));
"""
    run = subprocess.run([node, "-e", program], input=json.dumps({"pub": server._b64(public), "text": text}),
                         capture_output=True, text=True, check=True, timeout=60)
    out = json.loads(run.stdout)
    import hashlib
    assert out["hashes"] == [hashlib.sha256(b"\7" * n).hexdigest() for n in (0, 1, 55, 56, 63, 64, 65, 200)]
    for box in out["boxes"]:
        args = [server._unb64(box[k]) for k in ("key", "salt", "body", "tag")]
        assert crypto.unseal(private, public, b"codeABC234", b"test", *args).decode() == text
        assert crypto.unseal(private, public, b"codeABC235", b"test", *args) is None
        assert crypto.unseal(private, public, b"codeABC234", b"apply", *args) is None


def test_unseal_rejects_tampering_and_weak_keys():
    private, public = crypto.keypair()
    box = crypto.seal(public, b"s", b"p", b"hello")
    assert crypto.unseal(private, public, b"s", b"p", **box) == b"hello"
    for field in box:
        bad = dict(box, **{field: bytes([box[field][0] ^ 1]) + box[field][1:]})
        assert crypto.unseal(private, public, b"s", b"p", **bad) is None
    assert crypto.unseal(private, public, b"s", b"p", bytes(32), box["salt"], box["body"], box["tag"]) is None


def test_page_and_headers(pair):
    reply, body = request(pair, "GET", "/")
    policy = reply.headers["Content-Security-Policy"]
    assert reply.status == 200 and b"Set up your TV" in body
    assert "default-src 'none'" in policy and "unsafe" not in policy and reply.headers["Cache-Control"] == "no-store"
    text = body.decode()
    assert not re.search(r"(src|href)\s*=|@import|//cdn", text)
    assert pair.code not in text and server._b64(pair.token) not in text
    assert pair.qr_url.split("#")[0] == pair.url


@pytest.mark.parametrize("via", ["qr", "code"])
def test_whole_exchange_then_the_server_stops(pair, via):
    status, found = call(pair, "found", {}, via=via)
    assert status == 200 and found["found"][0]["login"]
    status, tested = call(pair, "test", {"url": "smb://nas", "username": "u", "password": "p"}, via=via)
    assert tested["choose"] and pair.callbacks.tested == [
        {"url": "smb://nas/", "bare": True, "username": "u", "password": "p"}]
    status, done = call(pair, "apply", SOURCE, via=via)
    assert done["ok"] and pair.callbacks.applied[0].sources[0].password == "s3cret-é"
    assert request(pair, "GET", "/")[0].status == 410  # only the result is left to fetch
    assert call(pair, "test", {"url": "smb://nas/x"}, via=via)[1]["error"] == "finished"
    assert not pair.ended
    assert request(pair, "GET", "/api/job?id=%s&seen=1" % pair._job_id)[0].status == 200
    assert wait_for(lambda: pair.ended == ["success"])

    def closed():
        try:
            request(pair, "GET", "/")
            return False
        except OSError:
            return True
    assert wait_for(closed)


def test_a_failed_apply_keeps_the_server_open(pair):
    pair.callbacks.ok = False
    assert call(pair, "apply", SOURCE)[1]["problem"] == "login"
    time.sleep(0.8)
    assert not pair.ended and request(pair, "GET", "/")[0].status == 200


def test_result_outlives_the_setup_screen(monkeypatch):
    go, now, ended = threading.Event(), [0.0], []
    callbacks = Callbacks()
    callbacks.apply = lambda prof: go.wait(5) and {"ok": True}
    srv = server.PairingServer("127.0.0.1", callbacks, ended.append, clock=lambda: now[0])
    srv.start()
    box = sealed(srv, "apply", SOURCE)
    job = json.loads(request(srv, "POST", "/api/apply", box)[1])["job"]
    srv.finish()
    go.set()
    assert wait_for(lambda: srv.accepted)
    assert json.loads(request(srv, "POST", "/api/apply", box)[1]) == {"job": job}
    assert json.loads(request(srv, "GET", "/api/job?id=" + job)[1])["ok"]
    now[0] = server.LINGER + 1
    assert wait_for(lambda: ended == ["success"] and not srv.is_open)


@pytest.mark.parametrize("busy", [True, False])
def test_closing_the_screen_ends_the_server_when_nothing_was_accepted(busy):
    go, callbacks = threading.Event(), Callbacks()
    callbacks.apply = lambda prof: go.wait(5) and {"ok": False}
    srv = server.PairingServer("127.0.0.1", callbacks)
    srv.start()
    if busy:
        assert request(srv, "POST", "/api/apply", sealed(srv, "apply", SOURCE))[0].status == 202
    srv.finish()
    assert srv.is_open == busy
    go.set()
    assert wait_for(lambda: not srv.is_open)


def test_wrong_codes_lock_and_close(pair):
    lefts = [call(pair, "found", {}, via="code", secret=b"codeAAAAAA")[1] for _ in range(5)]
    assert [x.get("left") for x in lefts] == [4, 3, 2, 1, None] and lefts[-1]["error"] == "locked"
    assert call(pair, "found", {})[1]["error"] == "locked"  # even with the right secret
    assert wait_for(lambda: pair.ended == ["locked"])


def test_replay_and_moving_a_message_to_another_action(pair):
    box = sealed(pair, "test", {"url": "smb://nas/x"})
    first, again = [json.loads(request(pair, "POST", "/api/test", box)[1]) for _ in range(2)]
    assert first == again and wait_for(lambda: pair.callbacks.tested)  # asked again: same job, run once
    changed = dict(box, body=box["body"][:-4] + "AAAA")
    assert request(pair, "POST", "/api/test", changed)[0].status == 409
    assert call(pair, "test", {"url": "smb://nas/y"})[0] == 200
    assert request(pair, "POST", "/api/test", box)[0].status == 409
    assert len(pair.callbacks.tested) == 2
    assert call(pair, "apply", SOURCE, signed_for="test")[0] == 403
    assert not pair.callbacks.applied


@pytest.mark.parametrize("headers,drop,status", [
    ({"Host": "evil.example"}, (), 421), ({"Host": "127.0.0.1"}, (), 421), ({}, ("Host",), 421),
    ({"Origin": "http://evil.example"}, (), 403), ({"Origin": "null"}, (), 403), ({}, ("Origin",), 403),
    ({"Sec-Fetch-Site": "cross-site"}, (), 403), ({"Content-Type": "text/plain"}, (), 415),
    ({"Content-Length": "99999999"}, (), 413), ({"Content-Length": "-1"}, (), 411), ({}, ("Content-Length",), 411),
])
def test_refused_posts(pair, headers, drop, status):
    body = sealed(pair, "apply", SOURCE) if status != 413 else b""
    assert request(pair, "POST", "/api/apply", body, headers, drop)[0].status == status
    assert not pair.callbacks.applied


def test_rebinding_get_and_unknown_paths(pair):
    assert request(pair, "GET", "/", headers={"Host": "evil.example:80"})[0].status == 421
    assert request(pair, "GET", "/api/hello", headers={"Sec-Fetch-Site": "cross-site"})[0].status == 403
    assert request(pair, "GET", "/../../etc/passwd")[0].status == 404
    assert request(pair, "GET", "/api/job?id=%C3%A9")[0].status == 404
    assert request(pair, "PUT", "/")[0].status == 501


@pytest.mark.parametrize("body", [b"", b"[]", b"{}", b"\xff", b"[" * 20000, b'{"via":"qr","key":1}'])
def test_malformed_bodies(pair, body):
    assert request(pair, "POST", "/api/apply", body)[0].status == 400


def test_invalid_profile_is_explained(pair):
    status, reply = call(pair, "apply", {"version": 1, "sources": [
        {"name": "x", "url": "smb://u:p@nas/x/", "content": "movies"}]})
    assert status == 422 and "user name" in reply["message"]


def test_a_playlist_address_alone(pair):
    address = "https://example.com/get.php?username=u&password=t0ken"
    assert call(pair, "apply", {"version": 1, "sources": [], "live_tv": address})[1]["ok"]
    assert pair.callbacks.applied[0].live_tv == address and not pair.callbacks.applied[0].sources


def test_a_bad_playlist_address_is_explained_without_repeating_it(pair):
    for bad in ("ftp://example.com/t0ken", "http://t0ken@example.com/", "plugin://t0ken"):
        status, reply = call(pair, "apply", {"version": 1, "sources": [], "live_tv": bad})
        assert status == 422 and "live_tv" in reply["message"] and "t0ken" not in reply["message"]


def test_only_one_job_at_a_time(pair):
    pair.callbacks.found = lambda: time.sleep(0.5) or []
    assert request(pair, "POST", "/api/found", sealed(pair, "found", {}))[0].status == 202
    assert request(pair, "POST", "/api/found", sealed(pair, "found", {}))[0].status == 429


def test_idle_connections_do_not_block_others(pair, monkeypatch):
    host, port = pair.authority.split(":")
    idle = [socket.create_connection((host, int(port))) for _ in range(server.MAX_CONNECTIONS - 1)]
    try:
        assert request(pair, "GET", "/")[0].status == 200
    finally:
        for sock in idle:
            sock.close()


def test_slow_client_is_cut_off(pair, monkeypatch):
    monkeypatch.setattr(server, "REQUEST_DEADLINE", 0.5)
    host, port = pair.authority.split(":")
    sock = socket.create_connection((host, int(port)))
    sock.settimeout(3)
    start = time.monotonic()
    try:
        while time.monotonic() - start < 3:
            sock.sendall(b"G")
            time.sleep(0.1)
        raise AssertionError("still open")
    except OSError:
        pass
    assert time.monotonic() - start < 2


def test_timeout():
    now, ended = [0.0], []
    srv = server.PairingServer("127.0.0.1", Callbacks(), ended.append, lifetime=60, clock=lambda: now[0])
    srv.start()
    now[0] = 61
    assert wait_for(lambda: ended == ["timeout"])


def test_codes_are_random_and_unambiguous():
    codes = set()
    for _ in range(30):
        srv = server.PairingServer("127.0.0.1", Callbacks())
        codes.add(srv.code)
        srv._http.server_close()
    assert len(codes) == 30 and all(re.match(r"[A-HJKMNP-Z2-9]{6}\Z", c) for c in codes)


def test_base64_helper():
    assert server._unb64(server._b64(b"\xff\xfe\x00")) == b"\xff\xfe\x00"
    for bad in ("a+b", "a\n", None, "é"):
        with pytest.raises(ValueError):
            server._unb64(bad)

"""Discovery against real sockets: small responders on the loopback network."""
import http.server
import socket
import struct
import threading
import time

import pytest
from lantern import discovery, netcheck
from lantern.discovery import mdns, netbios, nfs, scan


def name(text):
    return b"".join(bytes([len(p)]) + p.encode() for p in text.split(".")) + b"\0"


def record(owner, kind, body):
    return owner + struct.pack(">HHIH", kind, 0x8001, 120, len(body)) + body


def answer(service, instance, host, address, port, text=b""):
    """A reply that uses name compression, as real responders do."""
    head = struct.pack(">HHHHHH", 0, 0x8400, 0, 1, 0, 3)
    pointer = b"\xc0\x0c"  # the service name at offset 12
    full = bytes([len(instance)]) + instance.encode() + pointer
    ptr = record(name(service), 12, full)
    srv = record(full, 33, struct.pack(">HHH", 0, 0, port) + name(host))
    return head + ptr + srv + record(full, 16, text or b"\0") + record(name(host), 1, socket.inet_aton(address))


@pytest.fixture
def responder():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))
    sock.settimeout(5)
    replies, queries = [], []

    def serve():
        while True:
            try:
                data, sender = sock.recvfrom(2000)
            except OSError:
                return
            queries.append(data)
            for reply in replies:
                sock.sendto(reply, sender)
    threading.Thread(target=serve, daemon=True).start()
    yield sock.getsockname(), replies, queries
    sock.close()


def test_mdns_browse(responder):
    target, replies, queries = responder
    replies += [b"junk", b"\0" * 12, answer("_smb._tcp.local", "My NAS", "nas.local", "10.9.8.7", 445),
                answer("_webdav._tcp.local", "Cloud", "nas.local", "10.9.8.7", 8080, b"\x0apath=/dav/\x03u=x"),
                answer("_ipp._tcp.local", "Printer", "p.local", "10.9.8.8", 631)]
    got = mdns.browse(("_smb._tcp.local", "_webdav._tcp.local"), "127.0.0.1", 0.6, target=target)
    assert sorted(tuple(s[:5]) for s in got) == [
        ("_smb._tcp.local", "My NAS", "nas.local", "10.9.8.7", 445),
        ("_webdav._tcp.local", "Cloud", "nas.local", "10.9.8.7", 8080)]
    assert [s.text for s in got if s.port == 8080] == [{"path": "/dav/", "u": "x"}]
    assert queries[0][12:].startswith(name("_smb._tcp.local"))


@pytest.mark.parametrize("data", [
    b"", b"\0" * 11, struct.pack(">6H", 0, 0x8400, 0, 1, 0, 0) + b"\xc0\x0c",
    struct.pack(">6H", 0, 0x8400, 0, 9, 0, 0) + b"\x3fabc", struct.pack(">6H", 0, 0x8400, 9, 0, 0, 0),
    record(struct.pack(">6H", 0, 0x8400, 0, 1, 0, 0) + b"\0", 1, b"\1\2\3\4")[:-2]])
def test_mdns_damaged_packets(data):
    with pytest.raises(ValueError):
        mdns.parse(data)


def test_scan_finds_open_ports_and_stops():
    with socket.create_server(("127.0.0.1", 0)) as server:
        port = server.getsockname()[1]
        assert list(scan.open_ports([("127.0.0.1", port), ("127.0.0.2", 1), ("127.0.0.3", port)])) == [("127.0.0.1", port)]
        assert list(scan.open_ports([("127.0.0.1", port)], stop=lambda: True)) == []


def test_scan_gives_up_on_silent_targets(monkeypatch):
    # A saturated listen queue still completes connections on macOS. Keep the real
    # loopback sockets and selector, but simulate a peer that never signals readiness.
    class SilentSelector(scan.selectors.DefaultSelector):
        def select(self, timeout=None):
            time.sleep(timeout)
            return []

    monkeypatch.setattr(scan.selectors, "DefaultSelector", SilentSelector)
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        start = time.monotonic()
        assert list(scan.open_ports([server.getsockname()] * 100, timeout=0.2, limit=50)) == []
        assert 0.35 < time.monotonic() - start < 3  # two batches of 50


def test_neighbours_only_on_private_networks():
    hosts = scan.neighbours("192.168.1.20")
    assert len(hosts) == 253 and "192.168.1.20" not in hosts
    assert scan.neighbours("8.8.8.8") == [] and scan.neighbours("127.0.0.1") == []


def rpc_server(handler):
    """An ONC RPC server over TCP; handler(program, procedure) -> result bytes."""
    server = socket.create_server(("127.0.0.1", 0))

    def serve():
        while True:
            try:
                conn, _ = server.accept()
            except OSError:
                return
            with conn:
                size = struct.unpack(">I", conn.recv(4))[0] & 0x7FFFFFFF
                call = conn.recv(size)
                xid, _, _, program, _, procedure = struct.unpack_from(">6I", call)
                body = struct.pack(">6I", xid, 1, 0, 0, 0, 0) + handler(program, procedure)
                # Two fragments, to exercise record marking.
                conn.sendall(struct.pack(">I", 8) + body[:8] + struct.pack(">I", 0x80000000 | len(body) - 8) + body[8:])
    threading.Thread(target=serve, daemon=True).start()
    return server


def xdr(text):
    raw = text.encode()
    return struct.pack(">I", len(raw)) + raw + b"\0" * (-len(raw) % 4)


def test_nfs_exports():
    listing = b"".join(struct.pack(">I", 1) + xdr(path) + struct.pack(">I", 1) + xdr("10.0.0.0/8") + struct.pack(">I", 0)
                       for path in ("/export/films", "/", "/export/tv shows")) + struct.pack(">I", 0)
    mount = rpc_server(lambda program, procedure: listing if (program, procedure) == (100005, 5) else b"")
    portmap = rpc_server(lambda program, procedure: struct.pack(">I", mount.getsockname()[1]))
    broken = rpc_server(lambda program, procedure: b"\xff\xff\xff\xff" * 3)
    try:
        assert nfs.exports("127.0.0.1", portmap=portmap.getsockname()[1]) == ["/export/films", "/export/tv shows"]
        assert nfs.exports("127.0.0.1", portmap=broken.getsockname()[1]) == []
        assert nfs.exports("127.0.0.1", portmap=1) == []
    finally:
        for server in (mount, portmap, broken):
            server.close()


def test_netbios_name():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))

    def serve():
        data, sender = sock.recvfrom(1000)
        entries = b"WORKGROUP".ljust(15) + b"\x00\x84\x00" + b"NAS".ljust(15) + b"\x20\x04\x00"
        sock.sendto(data[:2] + b"\x84\0\0\0\0\1\0\0\0\0" + data[12:46] + b"\0\x21\0\1" + b"\0\0\0\0\0\x40\2" + entries, sender)
    threading.Thread(target=serve, daemon=True).start()
    assert netbios.host_name("127.0.0.1", port=sock.getsockname()[1]) == "NAS"
    sock.close()
    assert netbios.host_name("127.0.0.1", timeout=0.1, port=1) is None


class Dav(http.server.BaseHTTPRequestHandler):
    def do_PROPFIND(self):
        self.send_response(401 if self.path.startswith("/locked") else 207)
        self.end_headers()

    def log_message(self, *args):
        pass


@pytest.fixture
def dav():
    server = http.server.HTTPServer(("127.0.0.1", 0), Dav)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[1]
    server.shutdown()
    server.server_close()


def test_whole_search(responder, dav):
    target, replies, _ = responder
    replies += [answer("_smb._tcp.local", "NAS", "nas.invalid", "127.0.0.1", 445),
                answer("_smb._tcp.local", "PC", "pc.invalid", "127.0.0.2", 445),
                answer("_webdav._tcp.local", "Cloud", "nas.invalid", "127.0.0.1", dav, b"\x09path=/dav"),
                answer("_webdav._tcp.local", "Vault", "nas.invalid", "127.0.0.1", dav, b"\x0cpath=/locked")]
    found = []
    search = discovery.Discovery(
        "127.0.0.1", lambda url: ["Films", "print$", "IPC$", "stuff"] if url == "smb://127.0.0.1/" else [],
        found.append, neighbours=lambda a: [], mdns_target=target)
    search.run()
    assert {f.host for f in found} == {"nas.invalid", "pc.invalid"}
    got = [tuple(f)[:4] for f in sorted(found, key=discovery.rank)]
    assert got == [
        ("Films", "nas", "smb://127.0.0.1/Films/", False), ("Cloud", "nas", "dav://127.0.0.1:%d/dav/" % dav, False),
        ("stuff", "nas", "smb://127.0.0.1/stuff/", False),
        ("Vault", "nas", "dav://127.0.0.1:%d/locked/" % dav, True), ("pc", "pc", "smb://127.0.0.2/", True)]


def test_stable_url(monkeypatch):
    names = {"nas.lan": "10.0.0.5", "nas": "10.0.0.9"}

    def lookup(name):
        if name not in names:
            raise OSError
        return names[name]
    monkeypatch.setattr(discovery.socket, "gethostbyname", lookup)

    def stable(url, host):
        return discovery.stable_url(discovery.Found("x", "x", url, False, host))
    assert stable("smb://10.0.0.5/a b/", "nas.lan") == "smb://nas.lan/a b/"
    assert stable("smb://10.0.0.5/", "nas.lan") == "smb://nas.lan/"
    assert stable("nfs://10.0.0.9:2050/x/", "nas.local") == "nfs://nas:2050/x/"
    assert stable("smb://10.0.0.5/a/", "other") == "smb://10.0.0.5/a/"
    assert stable("smb://10.0.0.5/a/", None) == "smb://10.0.0.5/a/"


def test_search_is_cancelled_quickly_even_if_a_listing_hangs(responder):
    target, replies, _ = responder
    replies.append(answer("_smb._tcp.local", "NAS", "nas.invalid", "127.0.0.1", 445))
    found, inside = [], threading.Event()

    def hang(url):
        inside.set()
        time.sleep(4)
        return ["Late"]
    search = discovery.Discovery("127.0.0.1", hang, found.append, neighbours=lambda a: [], mdns_target=target)
    thread = threading.Thread(target=search.run)
    thread.start()
    assert inside.wait(5)
    start = time.monotonic()
    search.cancel()
    thread.join(2)
    assert not thread.is_alive() and time.monotonic() - start < 1 and not found


def test_netcheck(dav):
    base = "dav://127.0.0.1:%d" % dav
    assert netcheck.explain(base + "/dav/") is None
    assert netcheck.explain(base + "/locked/", "u", "p") == "login"
    assert netcheck.explain("davs://127.0.0.1:%d/" % dav) == "tls"
    assert netcheck.explain("http://127.0.0.1:1/") == "unreachable"
    assert netcheck.explain("smb://127.0.0.1:1/x/") == "unreachable"

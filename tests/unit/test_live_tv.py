"""The Live TV add-on without Kodi: reading playlists, the saved list, and the hand-over from the setup add-on."""
import gzip
import io
import json
import os
import stat
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from conftest import ROOT
from lantern import apply, livetv, profile, provision
from lantern.state import State
from test_apply import FakePort

sys.path.insert(0, str(ROOT / "addons/plugin.video.lantern.tv/resources/lib"))
from lantern_tv import fetch, m3u, store  # noqa: E402

BASE = "http://example.com/tv/list.m3u?token=s3cret99"


def channels(text, base=BASE, **more):
    data = text if isinstance(text, bytes) else text.encode()
    return list(m3u.parse(io.BytesIO(data), base, **more))


def one(entry, base=BASE):
    found = channels("#EXTM3U\n" + entry, base)
    assert len(found) == 1
    return found[0]


# Parsing

def test_attributes_in_any_order_with_bom_and_crlf():
    found = channels(b"\xef\xbb\xbf#EXTM3U x-tvg-url=\"http://example.com/epg\"\r\n"
                     b"#EXTINF:-1 group-title=\"News, World\" tvg-logo=\"http://example.com/a.png\" tvg-id=\"a\",One, two\r\n"
                     b"http://example.com/1.ts\r\n\r\n"
                     b"#EXTINF:-1 tvg-id='b' tvg-name=\"Named\" ,\r\nhttp://example.com/2.ts\r\n")
    assert [(c.name, c.groups, c.logo) for c in found] == [
        ("One, two", ("News, World",), "http://example.com/a.png"), ("Named", (), "")]


@pytest.mark.parametrize("line,name", [
    ("#EXTINF:-1,Plain", "Plain"), ("#EXTINF:0,", "Channel 1"), ("#EXTINF:-1 tvg-id=\"a\"", "Channel 1"),
    ('#EXTINF:-1 tvg-name="x" y",Broken quote', "Broken quote"), ("#extinf:-1,Lower", "Lower"),
    ("#EXTINF:-1,[COLOR red][B]Red[/B][/COLOR] [HD]", "Red (HD)"), ("#EXTINF:-1,[[B]B]x", "( B)x"),
    ("#EXTINF:-1,a\x07b\u202ec\u200b", "a b c"), ("#EXTINF:-1,$INFO[System.Time]", "$INFO(System.Time)"),
    ("#EXTINF:-1," + "x" * 500, "x" * 119 + "…"),
])
def test_names(line, name):
    assert one(line + "\nhttp://example.com/1").name == name


def test_text_that_is_not_utf8():
    assert channels(b"#EXTM3U\n#EXTINF:-1,Fran\xe7ais\nhttp://example.com/1")[0].name == "Français"


def test_group_line_applies_to_one_channel():
    found = channels("#EXTM3U\n#EXTINF:-1,A\n#EXTGRP:Sport;Local\nhttp://example.com/1\n#EXTINF:-1,B\nhttp://example.com/2")
    assert [c.groups for c in found] == [("Sport", "Local"), ()]


def test_headers():
    entry = ("#EXTINF:-1,A\n#EXTVLCOPT:http-user-agent=Box 1.0; a&b\n#EXTVLCOPT:http-referrer=http://example.com/?a=1\n"
             "#EXTVLCOPT:network-caching=1000\n#KODIPROP:inputstream=inputstream.adaptive\n")
    found = one(entry + "http://example.com/1.m3u8")
    assert found.headers == (("Referer", "http://example.com/?a=1"), ("User-Agent", "Box 1.0; a&b"))
    assert m3u.with_headers(found.url, found.headers) == (
        "http://example.com/1.m3u8|Referer=http%3A%2F%2Fexample.com%2F%3Fa%3D1&User-Agent=Box%201.0%3B%20a%26b")
    inline = one("#EXTINF:-1,A\nhttp://example.com/1|user-agent=X%0d%0aEvil%3a1&verifypeer=false&customrequest=PUT&Cookie=a%3Db")
    assert inline.url == "http://example.com/1" and inline.headers == (("Cookie", "a=b"), ("User-Agent", "XEvil:1"))
    assert one(entry + "udp://@239.1.1.1:5000").headers == ()


@pytest.mark.parametrize("line,url", [
    ("live/1.ts", "http://example.com/tv/live/1.ts"), ("/x y/1", "http://example.com/x%20y/1"),
    ("//other.example.com/1", "http://other.example.com/1"), ("RTMP://example.com/a", "rtmp://example.com/a"),
    ("rtsp://u:p@example.com/a", "rtsp://u:p@example.com/a"), ("rtp://@239.0.0.1:1234", "rtp://@239.0.0.1:1234"),
])
def test_accepted_addresses(line, url):
    assert one("#EXTINF:-1,A\n" + line).url == url


@pytest.mark.parametrize("line", [
    "plugin://plugin.video.x/?a", "special://home/x.ts", "script://x", "file:///etc/passwd", "smb://nas/x.ts", "javascript:x",
    "PLUGIN://x/", "stack://http://a/1 , http://a/2", "http://", "http://[::1", "http://a:port/", "C:\\x.ts", "concat:http://a",
    "http://exam\x01ple.com/", "http://a\\@b/", "ftp://example.com/x.ts", "http://example.com/" + "x" * 5000,
])
def test_refused_addresses(line):
    found = channels("#EXTM3U\n#EXTINF:-1,Bad\n%s\n#EXTINF:-1,Good\nhttp://example.com/1" % line)
    assert [c.name for c in found] == ["Good"]


def test_entries_next_to_a_playlist_file():
    text = "#EXTM3U\n%s\n"
    for good in ("a.ts", "sub/b.mkv", "http://example.com/1"):
        assert len(channels(text % good, "/sdcard/tv/")) == 1
    assert channels(text % "a.ts", "/sdcard/tv/")[0].url == "/sdcard/tv/a.ts"
    for bad in ("../a.ts", "/etc/a.ts", "sub/../../a.ts", "x.strm", "..\\a.ts", "\\\\nas\\a.ts", "passwd"):
        with pytest.raises(m3u.NotPlaylist):
            channels(text % bad, "/sdcard/tv/")


def test_duplicates_and_equal_names():
    entry = "#EXTINF:-1,A\nhttp://example.com/1\n"
    found = channels("#EXTM3U\n" + entry * 3 + "#EXTINF:-1,A\nhttp://example.com/2\n")
    assert len(found) == 2 and len({c.id for c in found}) == 2


def test_ids_survive_a_new_token_and_do_not_show_the_address():
    ids = [one("#EXTINF:-1,A\nhttp://example.com/%s/1" % token).id for token in ("aaa", "bbb")]
    assert ids[0] == ids[1] and len(ids[0]) == 16


def test_logos_that_hold_the_login_are_left_out():
    private = m3u.secrets("http://example.com/get.php?username=someone&password=hunter2x&type=m3u_plus&output=ts")
    assert private == {"someone", "hunter2x"}
    entry = '#EXTM3U\n#EXTINF:-1 tvg-logo="%s",A\nhttp://example.com/1'
    for address, kept in (("http://example.com/logo/a.png", True), ("http://example.com/hunter2x/a.png", False),
                          ("http://u:p@example.com/a.png", False), ("special://x/a.png", False), ("image://x", False)):
        assert bool(channels(entry % address, private=private)[0].logo) == kept
    assert m3u.secrets("https://example.com/k9f8a7s6d5/list.m3u") == {"k9f8a7s6d5"}


@pytest.mark.parametrize("text", ["", "#EXTM3U\n", "<html><body>\nLog in\n</html>", "\0\0G\0", "#EXTM3U\n#EXTINF:-1,A\nplugin://x/"])
def test_not_a_playlist(text):
    with pytest.raises(m3u.NotPlaylist):
        channels(text)


@pytest.mark.parametrize("text", [
    "#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:4\n#EXTINF:4,\na.ts\n",
    "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1\nlow.m3u8\n"])
def test_a_single_stream(text):
    with pytest.raises(m3u.IsStream):
        channels(text)


def test_very_long_lines_are_skipped():
    found = channels(b"#EXTM3U\n#EXTINF:-1,A\nhttp://example.com/1\n" + b"x" * 200_000 + b"\n#EXTINF:-1,B\nhttp://example.com/2\n")
    assert [c.name for c in found] == ["A", "B"]


def test_odd_input_is_never_an_error():
    seed = b'#EXTM3U\n#EXTINF:-1 tvg-logo="//[" a="b,c",N\nhttp://[x/|a=%zz&=&User-Agent\n//[\n#EXTGRP:\n#EXTVLCOPT:x\n'
    for cut in range(len(seed)):
        for data in (seed[:cut], seed[cut:], seed[:cut] + b"\xff\"\r" + seed[cut:]):
            try:
                channels(data)
            except (m3u.NotPlaylist, m3u.IsStream):
                pass


# The saved list

def many(count):
    lines = ["#EXTM3U"]
    for i in range(count):
        lines.append('#EXTINF:-1 tvg-id="c%d" group-title="Group %d",Channel number %d\nhttp://example.com/u/p/%d.ts' % (i, i % 200, i, i))
    return "\n".join(lines).encode()


@pytest.fixture
def now():
    return [1_800_000_000.0]


@pytest.fixture
def box(tmp_path, now):
    return store.Store(str(tmp_path / "data"), clock=lambda: now[0])


def test_twenty_thousand_channels(box):
    begin = time.monotonic()
    box.save_channels(BASE, m3u.parse(io.BytesIO(many(20_000)), BASE))
    assert time.monotonic() - begin < 15  # about 1 s on an idle PC
    begin = time.monotonic()
    saved = box.channels(BASE)
    groups = saved.groups()
    total, rows = saved.page(500, 500, group=groups[3][0])
    assert time.monotonic() - begin < 1
    assert len(groups) == 200 and groups[3][1:] == ("Group 3", 100) and (total, rows) == (100, [])
    total, rows = saved.page(0, 500, words="NUMBER 1999")
    assert total == 12 and rows[0][1] == "Channel number 1999"
    assert saved.get(rows[0][0])[2] == "http://example.com/u/p/1999.ts"
    assert saved.get("nothing") is None and saved.total == 20_000


def test_when_to_ask_the_server_again(box, now):
    box.save_channels(BASE, channels("#EXTM3U\nhttp://example.com/1"))
    saved = box.channels(BASE)
    assert not saved.due
    now[0] += store.FRESH + 1
    assert saved.due
    saved.failed()
    assert not saved.due and not box.channels(BASE).due
    now[0] += store.PAUSE + 1
    assert saved.due
    now[0] -= 10 * store.FRESH  # a TV whose clock was wrong
    assert saved.due
    assert box.channels("http://example.com/other") is None


def test_a_failed_read_keeps_the_old_list(box):
    box.save_channels(BASE, channels("#EXTM3U\nhttp://example.com/1"))
    with pytest.raises(m3u.NotPlaylist):
        box.save_channels(BASE, m3u.parse(io.BytesIO(b"<html>"), BASE))
    assert box.channels(BASE).total == 1 and os.listdir(box.folder) == [store.CACHE]


def test_files_are_private_and_can_be_forgotten(box):
    assert box.address() is None
    box.save_address(BASE)
    box.save_channels(BASE, channels("#EXTM3U\nhttp://example.com/1"))
    for name in (store.ADDRESS, store.CACHE):
        assert stat.S_IMODE(os.stat(os.path.join(box.folder, name)).st_mode) == 0o600
    assert box.address() == BASE
    box.forget()
    assert os.listdir(box.folder) == [] and box.address() is None


@pytest.mark.parametrize("data", [b"", b"{", b"[]", b'{"address": 3}', b"\xff"])
def test_damaged_files(box, data):
    os.makedirs(box.folder)
    for name in (store.ADDRESS, store.CACHE):
        with open(os.path.join(box.folder, name), "wb") as out:
            out.write(data)
    assert box.address() is None and box.channels(BASE) is None


# Fetching

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.server.seen.append((self.path, dict(self.headers)))
        status, headers, body = self.server.replies[self.path]
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def web():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.replies, server.seen = {}, []
    server.address = "http://127.0.0.1:%d" % server.server_address[1]
    threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


LIST = b"#EXTM3U\n#EXTINF:-1,A\n1.ts\n"


def names(address):
    return fetch.web(address, "Test/1", lambda stream, base: [(c.name, c.url) for c in m3u.parse(stream, base)])


def test_fetch_follows_redirects_and_unpacks(web):
    web.replies.update({"/a": (302, {"Location": "/b/list"}, b""), "/b/list": (200, {}, gzip.compress(LIST))})
    assert names(web.address + "/a") == [("A", web.address + "/b/1.ts")]
    assert web.seen[0][1]["User-Agent"] == "Test/1"


@pytest.mark.parametrize("reply,kind", [
    ((401, {}, b""), "login"), ((403, {}, b""), "login"), ((404, {}, b""), "notfound"), ((500, {}, b""), "other"),
    ((302, {"Location": "file:///etc/passwd"}, b""), "other"), ((302, {"Location": "ftp://example.com/"}, b""), "other"),
    ((200, {"Content-Length": "9999"}, LIST), "unreachable"), ((200, {}, gzip.compress(LIST)[:-9]), "unreachable"),
    ((200, {}, LIST + b"#" * 5000), "big"), ((200, {}, gzip.compress(LIST + b"#" * 5000)), "big"),
])
def test_fetch_problems(web, monkeypatch, reply, kind):
    monkeypatch.setattr(fetch, "MAX_BYTES", 4096)
    web.replies["/secret-token"] = reply
    with pytest.raises(fetch.FetchError) as err:
        names(web.address + "/secret-token")
    assert err.value.kind == kind and "secret" not in str(err.value)


def test_fetch_gives_up(web, monkeypatch):
    with pytest.raises(fetch.FetchError) as err:
        names("http://127.0.0.1:1/")
    assert err.value.kind == "unreachable"
    monkeypatch.setattr(fetch, "DEADLINE", -1)
    web.replies["/"] = (200, {}, LIST)
    with pytest.raises(fetch.FetchError):
        names(web.address + "/")


def test_what_a_channel_sends(web):
    web.replies.update({"/hls": (200, {"Content-Type": "text/plain"}, b"#EXTM3U\n#EXT-X-VERSION:3\n"),
                        "/ts": (200, {"Content-Type": "text/html"}, b"G" + bytes(500)),
                        "/typed": (200, {"Content-Type": "application/vnd.apple.mpegurl"}, b"")})
    assert [fetch.content_type(web.address + path, (("Referer", "r"),), "a") for path in ("/hls", "/ts", "/typed")] == [
        fetch.HLS, "video/mp2t", fetch.HLS]
    assert web.seen[0][1]["Referer"] == "r"
    fetch.content_type(web.address.replace("//", "//us%40er:pw@") + "/ts", (), "a")
    assert web.seen[-1][1]["Authorization"] == "Basic dXNAZXI6cHc="


# From a profile to the add-on

@pytest.fixture
def made(tmp_path):
    class Port(FakePort):
        files = {}

        def read_userdata(self, name):
            return self.files.get(name) if name == livetv.FILE else super().read_userdata(name)

        def write_userdata(self, name, data):
            if name == livetv.FILE:
                self.files = {**self.files, name: data}
            else:
                super().write_userdata(name, data)

        def scanning(self, kind=""):
            return False

        def scan(self, kind):
            pass
    logs = []
    prov = provision.Provisioner(Port({"smb://nas/films/": ([], ["A.mkv"])}), State(str(tmp_path / "state.json")), logs.append)
    prov.logs = logs
    return prov


def test_a_profile_with_only_a_playlist(web, made, tmp_path):
    web.replies["/get?token=s3cret99"] = (200, {}, LIST)
    address = web.address + "/get?token=s3cret99"
    wanted = profile.validate({"version": 1, "sources": [], "live_tv": address})
    result = made.provision(wanted)
    assert not result.needs_restart and made.state.phase == "configured"
    folder = tmp_path / "data"
    folder.mkdir()
    (folder / store.ADDRESS).write_bytes(made.port.files[livetv.FILE])
    assert store.Store(str(folder)).address() == address
    assert "s3cret" not in repr(made.logs) + repr(wanted) + str(wanted)
    assert "s3cret" not in (tmp_path / "state.json").read_text()


@pytest.mark.parametrize("reply,kind", [
    ((403, {}, b""), "login"), ((404, {}, b""), "playlist"), ((200, {}, b"<html>"), "playlist"), (None, "unreachable")])
def test_a_playlist_that_does_not_open_changes_nothing(web, made, reply, kind):
    web.replies["/s3cret"] = reply
    address = (web.address if reply else "http://127.0.0.1:1") + "/s3cret"
    wanted = profile.validate({"version": 1, "live_tv": address, "sources": [
        {"name": "Films", "url": "smb://nas/films/", "content": "movies"}]})
    with pytest.raises(apply.ApplyError) as err:
        made.provision(wanted)
    assert err.value.problems == [(livetv.NAME, kind)] and "s3cret" not in str(err.value)
    assert not made.port.files and made.port.writes == 0 and made.state.phase == "new"


def test_the_old_playlist_comes_back_if_the_folders_fail(web, made, monkeypatch):
    web.replies["/"] = (200, {}, LIST)
    made.port.files = {livetv.FILE: b"old"}

    def fail(plan, port):
        assert json.loads(port.files[livetv.FILE])["address"] == web.address + "/"
        raise apply.ApplyError("nothing was changed")
    monkeypatch.setattr(apply, "apply_plan", fail)
    with pytest.raises(apply.ApplyError):
        made.provision(profile.validate({"version": 1, "sources": [], "live_tv": web.address}))
    assert made.port.files == {livetv.FILE: b"old"}


def test_both_add_ons_mean_the_same_file():
    assert livetv.FILE == "addon_data/plugin.video.lantern.tv/" + store.ADDRESS

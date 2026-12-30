"""Live TV: a playlist from a phone, a remote or a profile, its lists, playing channels, and what stays private."""
import re
import sqlite3
import stat
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

import pytest

from harness import phone
from harness.screen import react, read_qr, setup_screen, wait_mode
from harness.util import wait_until

pytestmark = pytest.mark.addon
ROOT = "plugin://plugin.video.lantern.tv/"
DATA = "userdata/addon_data/plugin.video.lantern.tv"
CUSTOMER, TOKEN, STREAM_KEY = "someone77", "t0psecretplaylist", "s3cretstreamkey"
PLAYLIST = f"/get.php?username={CUSTOMER}&password={TOKEN}&type=m3u_plus"
SECONDS = 2  # length of a segment

LIST = """#EXTM3U
#EXTINF:-1 tvg-id="one" group-title="News" tvg-logo="{base}/logo.png",[COLOR red]First[/COLOR] News
{base}/live/{key}/one.m3u8
#EXTINF:-1 tvg-id="two" group-title="News",No Extension
{base}/live/{key}/two
#EXTINF:-1 tvg-id="three" group-title="Sport, Local",Transport Stream
#EXTVLCOPT:http-user-agent=Box 1.0; a&b
#EXTVLCOPT:http-referrer=http://example.com/?a=1&b=2
/live/{key}/three.ts
#EXTINF:-1 group-title="Sport, Local",Dead
{base}/live/{key}/dead.ts
#EXTINF:-1,Bad
plugin://plugin.video.other/?run=1
"""


class Provider:
    """A TV provider: the playlist, a live HLS stream with a moving window, and an endless transport stream."""

    def __init__(self, address, folder):
        self.segments = sorted(folder.glob("*.ts"))
        self.requests, self.agents, self.broken = [], {}, False
        self.started = time.monotonic()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                owner.answer(self)

            do_HEAD = do_GET

        class Server(ThreadingHTTPServer):
            daemon_threads = True

            def handle_error(self, request, client_address):
                pass

        self._httpd = Server((address, 0), Handler)
        self.base = "http://%s:%d" % self._httpd.server_address
        self.url = self.base + PLAYLIST
        threading.Thread(target=self._httpd.serve_forever, args=(0.05,), daemon=True).start()

    def stop(self):
        self._httpd.shutdown()
        self._httpd.server_close()

    def window(self):
        """What a live HLS server says now: three segments, no end."""
        first = int((time.monotonic() - self.started) / SECONDS)
        rows = "".join(f"#EXTINF:{SECONDS},\n/live/{STREAM_KEY}/seg{n % len(self.segments)}.ts\n" for n in range(first, first + 3))
        return f"#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:{SECONDS}\n#EXT-X-MEDIA-SEQUENCE:{first}\n{rows}".encode()

    def answer(self, request):
        self.requests.append(request.path)
        name = request.path.rsplit("/", 1)[1]
        self.agents.setdefault(name, []).append((request.headers.get("User-Agent"), request.headers.get("Referer")))
        kind, body, status = "application/octet-stream", b"", 200
        if self.broken:
            status = 503
        elif request.path == PLAYLIST:
            body = LIST.format(base=self.base, key=STREAM_KEY).encode()
        elif name in ("one.m3u8", "two"):
            kind, body = "application/vnd.apple.mpegurl", self.window()
        elif re.fullmatch(r"seg\d+\.ts", name):
            kind, body = "video/mp2t", self.segments[int(name[3:-3])].read_bytes()
        elif name == "three.ts":
            return self.endless(request)
        else:
            status = 404
        request.send_response(status)
        request.send_header("Content-Type", kind)
        request.send_header("Content-Length", str(len(body)))
        request.end_headers()
        if request.command != "HEAD":
            request.wfile.write(body)

    def endless(self, request):
        request.send_response(200)
        request.send_header("Content-Type", "video/mp2t")
        request.end_headers()
        if request.command == "HEAD":
            return
        for path in self.segments:
            if self.broken:
                return
            request.wfile.write(path.read_bytes())
            time.sleep(SECONDS / 2)


@pytest.fixture(scope="session")
def segments(tmp_path_factory):
    folder = tmp_path_factory.mktemp("live")
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=25:duration=60",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=60", "-c:v", "libx264", "-preset", "ultrafast",
                    "-pix_fmt", "yuv420p", "-g", str(25 * SECONDS), "-keyint_min", str(25 * SECONDS), "-sc_threshold", "0",
                    "-c:a", "aac", "-b:a", "64k", "-shortest", "-f", "segment", "-segment_time", str(SECONDS),
                    "-segment_format", "mpegts", str(folder / "%03d.ts")], check=True, timeout=100)
    return folder


@pytest.fixture
def provider(lan, segments):
    server = Provider(lan.add_address(20), segments)
    yield server
    server.stop()


def with_playlist(kodi, provider):
    kodi.drop_in_inbox({"version": 1, "sources": [], "live_tv": provider.url})
    kodi.start()
    wait_mode(kodi, "ready")
    assert setup_screen(kodi)["heading"] == "Live TV is ready"


def open_live_tv(kodi):
    kodi.rpc("GUI.ActivateWindow", window="videos", parameters=[ROOT, "return"])


def rows(kodi):
    """The labels of the list on the screen."""
    count = int(kodi.label("Container.NumItems") or 0)
    names = [f"Container.ListItemAbsolute({i}).Label" for i in range(count + 1)]
    shown = kodi.rpc("XBMC.GetInfoLabels", labels=names) if count else {}
    return [shown[n] for n in names if shown.get(n) and shown[n] != ".."]


def wait_rows(kodi, *wanted, timeout=20):
    def check():
        shown = rows(kodi)
        return shown if all(any(w in label for label in shown) for w in wanted) else None
    return wait_until(check, timeout, f"rows {wanted}")


def listing(kodi, path):
    return {item["label"]: item["file"] for item in kodi.rpc("Files.GetDirectory", directory=path, media="video")["files"]}


def go_to(kodi, wanted):
    """Move down to a row and press OK."""
    for _ in range(20):
        if wanted in kodi.label("ListItem.Label"):
            react(kodi, "Return")
            return
        kodi.press("Down", settle=0.3)
    raise AssertionError(f"{wanted} is not in the list: {rows(kodi)}")


def play(kodi, path):
    kodi.rpc("Player.Open", item={"file": path})


def assert_private(kodi, *more):
    """Nothing that identifies the customer is in a log or in the state of the setup add-on."""
    text = kodi.all_logs() + str(kodi.state())
    for secret in (CUSTOMER, TOKEN, PLAYLIST, *more):
        assert secret not in text, f"{secret} is in: " + "\n".join(line for line in text.splitlines() if secret in line)[:1500]


@pytest.mark.skipif(not phone.available(), reason="playwright is not installed")
def test_live_tv_phone_sends_only_a_playlist(make_kodi, provider, count_presses, tmp_path):
    kodi = make_kodi().start()
    wait_until(lambda: setup_screen(kodi)["url"], 30, "the pairing address")
    link = wait_until(lambda: read_qr(kodi, tmp_path / "tv.png"), 10, "a readable QR code")
    with phone.open_page(link) as page:
        address = page.get_by_label("Live TV playlist address")
        address.fill(provider.base + "/nothing-here")
        phone.send(page)
        page.get_by_text("there is no channel list at that address").wait_for(timeout=20000)
        assert setup_screen(kodi)["mode"] == "setup" and not (kodi.data / DATA / "playlist.json").exists()
        address.fill(provider.url)
        assert page.get_by_text("asks for it unencrypted").is_visible()
        phone.send(page)
        page.get_by_text("Live TV is ready on the TV").wait_for(timeout=20000)
        page.get_by_role("heading", name="Done").wait_for()
    shown = wait_mode(kodi, "ready")
    assert (shown["heading"], shown["action"]) == ("Live TV is ready", "Open Live TV")
    assert kodi.sources() == {}
    react(kodi, "Return")
    wait_rows(kodi, "All channels (4)", "News (2)", "Sport, Local (2)", "Search channels", "Refresh", "Change", "Forget")
    go_to(kodi, "News (2)")
    wait_rows(kodi, "First News", "No Extension")
    go_to(kodi, "First News")
    kodi.assert_playing(timeout=30)
    count_presses("phone with only a Live TV playlist, then a channel", kodi)
    for name in ("playlist.json", "channels.db"):
        assert stat.S_IMODE((kodi.data / DATA / name).stat().st_mode) == 0o600
    assert_private(kodi)


def test_live_tv_type_an_address(make_kodi, provider):
    kodi = make_kodi().start()
    wait_mode(kodi, "setup")
    react(kodi, "BackSpace")
    wait_until(lambda: kodi.window()["label"] == "Home", 10, "the home screen")
    open_live_tv(kodi)
    assert len(wait_rows(kodi, "Use your phone", "Type the playlist address", "Choose a playlist file")) == 3
    assert provider.requests == []
    go_to(kodi, "Type the playlist address")
    wait_until(lambda: kodi.condition("Window.IsActive(virtualkeyboard)"), 10, "the keyboard")
    kodi.rpc("Input.SendText", text=provider.url, done=True)
    wait_rows(kodi, "All channels (4)", "News (2)")
    go_to(kodi, "Forget playlist")
    wait_until(lambda: kodi.condition("Window.IsActive(yesnodialog)"), 10, "the question")
    react(kodi, "Left", "Return") if kodi.label("System.CurrentControl") != "Forget" else react(kodi, "Return")
    wait_rows(kodi, "Use your phone")
    assert list((kodi.data / DATA).iterdir()) == []
    assert_private(kodi)


def test_live_tv_plays_every_kind_of_channel(make_kodi, provider):
    """At the log level of a release, so stream addresses must stay out of the log too."""
    kodi = make_kodi(debug_log=False)
    with_playlist(kodi, provider)
    assert provider.requests == [PLAYLIST], "only the check of the address"
    channels = listing(kodi, ROOT + "?do=all")
    assert list(channels) == ["First News", "No Extension", "Transport Stream", "Dead"]
    react(kodi, "BackSpace")
    for name in ("First News", "No Extension", "Transport Stream"):
        play(kodi, channels[name])
        kodi.assert_playing(timeout=30)
        assert kodi.label("Player.Title") == name
        kodi.rpc("Player.Stop", playerid=1)
        wait_until(lambda: not kodi.rpc("Player.GetActivePlayers"), 10, "the end of playback")
    assert set(provider.agents["three.ts"]) == {("Box 1.0; a&b", "http://example.com/?a=1&b=2")}
    play(kodi, channels["Dead"])
    wait_until(lambda: "does not answer: notfound" in kodi.log(), 10, "the failure")
    time.sleep(2)
    assert not kodi.rpc("Player.GetActivePlayers")
    assert not any(STREAM_KEY in path or provider.base in path for path in channels.values())
    assert_private(kodi, STREAM_KEY, provider.base)


def test_live_tv_uses_the_saved_list_when_the_server_is_down(make_kodi, provider):
    kodi = make_kodi()
    with_playlist(kodi, provider)
    react(kodi, "Return")
    wait_rows(kodi, "All channels (4)")
    asked = provider.requests.count(PLAYLIST)
    kodi.press("BackSpace")
    wait_until(lambda: kodi.window()["label"] == "Home", 10, "the home screen")
    open_live_tv(kodi)
    wait_rows(kodi, "All channels (4)")
    assert provider.requests.count(PLAYLIST) == asked, "a fresh list needs no request"
    kodi.press("BackSpace")
    provider.broken = True
    with sqlite3.connect(kodi.data / DATA / "channels.db") as db:
        db.execute("UPDATE about SET value = value - 86400 WHERE key = 'read'")
    db.close()
    open_live_tv(kodi)
    wait_until(lambda: "the last saved list" in kodi.label("Control.GetLabel(402)") or
               kodi.condition("Window.IsVisible(notification)"), 10, "the notice")
    wait_rows(kodi, "All channels (4)", "News (2)")
    assert provider.requests.count(PLAYLIST) == asked + 1
    assert list(listing(kodi, ROOT + "?do=find&words=news")) == ["First News"]
    assert provider.requests.count(PLAYLIST) == asked + 1, "a server that failed is left alone for a while"
    provider.broken = False
    go_to(kodi, "Refresh the channel list")
    wait_until(lambda: provider.requests.count(PLAYLIST) == asked + 2, 10, "a new request")
    wait_rows(kodi, "All channels (4)")
    assert_private(kodi)


def test_live_tv_twenty_thousand_channels(make_kodi, provider, tmp_path):
    """From a file, as someone would have it on a USB stick."""
    kodi = make_kodi()
    path = tmp_path / "big.m3u"
    path.write_text("#EXTM3U\n" + "".join(
        f'#EXTINF:-1 tvg-id="c{i}" group-title="Group {i % 150}",Channel number {i}\nhttp://example.com/{STREAM_KEY}/{i}.ts\n'
        for i in range(20_000)))
    data = kodi.data / DATA
    data.mkdir(parents=True)
    (data / "playlist.json").write_text('{"version": 1, "address": "%s"}' % path)
    kodi.start()
    seconds = []
    for directory in (ROOT, ROOT, ROOT + "?do=all", ROOT + "?do=all&from=500"):
        begin = time.monotonic()
        found = listing(kodi, directory)
        seconds.append(round(time.monotonic() - begin, 2))
    assert "Channel number 999" in found and "More: 1001 to 1500 of 20000" in found
    print("first open, second open, 500 channels, next 500:", seconds)
    assert seconds[0] < 9 and max(seconds[1:]) < 4
    assert_private(kodi, STREAM_KEY)


def test_live_tv_a_stream_that_ends_is_not_logged(make_kodi, provider):
    kodi = make_kodi(debug_log=False)
    with_playlist(kodi, provider)
    channels = listing(kodi, ROOT + "?do=all")
    react(kodi, "BackSpace")
    for name in ("First News", "Transport Stream"):
        play(kodi, channels[name])
        kodi.assert_playing(timeout=30)
        provider.broken = True
        time.sleep(8)
        if kodi.rpc("Player.GetActivePlayers"):
            kodi.rpc("Player.Stop", playerid=1)
        provider.broken = False
    assert_private(kodi, STREAM_KEY)


def test_live_tv_from_its_own_menu_to_setup_and_back(make_kodi, provider):
    kodi = make_kodi().start()
    wait_mode(kodi, "setup")
    react(kodi, "BackSpace")
    wait_until(lambda: kodi.window()["label"] == "Home", 10, "the home screen")
    open_live_tv(kodi)
    wait_rows(kodi, "Use your phone")
    go_to(kodi, "Use your phone")
    wait_mode(kodi, "setup")
    kodi.drop_in_inbox({"version": 1, "sources": [], "live_tv": provider.url})
    wait_mode(kodi, "ready")
    react(kodi, "Return")
    wait_rows(kodi, "All channels (4)", "News (2)")
    go_to(kodi, "Search channels")
    wait_until(lambda: kodi.condition("Window.IsActive(virtualkeyboard)"), 10, "the keyboard")
    kodi.rpc("Input.SendText", text="stream", done=True)
    wait_until(lambda: rows(kodi) == ["Transport Stream"], 10, "the channel that was searched")
    react(kodi, "BackSpace")
    wait_rows(kodi, "All channels (4)")
    go_to(kodi, "Change playlist")
    wait_until(lambda: kodi.condition("Window.IsActive(selectdialog)"), 10, "the ways to give an address")
    react(kodi, "BackSpace")
    wait_until(lambda: not kodi.condition("Window.IsActive(selectdialog)"), 10, "the list")
    assert (kodi.data / DATA / "playlist.json").exists()
    assert_private(kodi)

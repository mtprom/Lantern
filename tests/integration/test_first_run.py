"""The first-run screen: phone pairing, network discovery, leaving it, shutdown."""
import socket
import time
from urllib.parse import urlsplit

import pytest

from conftest import PASSWORD, USERNAME
from harness import phone
from harness.screen import finish_setup, play_from_home, react, read_qr, setup_screen, wait_mode
from harness.slowlink import SlowLink
from harness.util import wait_until

pytestmark = pytest.mark.addon
needs_phone = pytest.mark.skipif(not phone.available(), reason="playwright is not installed")


def pairing_shown(kodi):
    return wait_until(lambda: setup_screen(kodi)["url"] and setup_screen(kodi), 30, "the pairing address")


def port_open(url):
    parts = urlsplit(url)
    try:
        socket.create_connection((parts.hostname, parts.port), 1).close()
        return True
    except OSError:
        return False


@needs_phone
def test_phone_scans_the_code_and_adds_a_share(make_kodi, servers, count_presses, tmp_path):
    server = servers("smb")
    kodi = make_kodi().start()
    shown = pairing_shown(kodi)
    link = wait_until(lambda: read_qr(kodi, tmp_path / "tv.png"), 10, "a readable QR code")
    assert link.startswith(shown["url"])
    with phone.open_page(link) as page:
        phone.fill_source(page, server.url("movies/"), USERNAME, PASSWORD)
        phone.send(page)
        page.get_by_text("Your media is on the TV").wait_for(timeout=20000)
    wait_mode(kodi, "ready", "restart")
    assert kodi.sources() == {"movies": server.url("movies/")}
    wait_until(lambda: not port_open(link), 15, "the pairing server to stop")
    finish_setup(kodi)
    assert count_presses("phone with QR code", kodi) <= 2


@needs_phone
def test_phone_can_start_playback(make_kodi, servers, count_presses, tmp_path):
    kodi = make_kodi().start()
    pairing_shown(kodi)
    link = wait_until(lambda: read_qr(kodi, tmp_path / "tv.png"), 10, "a readable QR code")
    with phone.open_page(link) as page:
        phone.fill_source(page, servers("smb").url("movies/"), USERNAME, PASSWORD)
        page.get_by_label("Start playing when it is ready").check()
        phone.send(page)
        kodi.assert_playing(timeout=40)
        page.get_by_text("Your media is on the TV").wait_for(timeout=20000)
    assert count_presses("phone with QR code, starts by itself", kodi) == 0


@pytest.fixture
def slow_pairing(make_kodi, servers, tmp_path):
    """(kodi, relay, link): a phone that reaches the TV through a relay."""
    server = servers("http")
    kodi = make_kodi().start()
    pairing_shown(kodi)
    link = wait_until(lambda: read_qr(kodi, tmp_path / "tv.png"), 10, "a readable QR code")
    parts = urlsplit(link)
    relay = SlowLink(parts.hostname, parts.port)
    relay.folder = server.url("movies/")
    yield kodi, relay, link
    relay.close()


@needs_phone
def test_phone_hears_of_success_although_the_tv_already_plays(slow_pairing):
    kodi, relay, link = slow_pairing
    with phone.open_page(link, relay.browser_args()) as page:
        phone.fill_source(page, relay.folder)
        relay.delay = 5
        phone.send(page)
        wait_mode(kodi, "ready")
        react(kodi, "Return")  # closes the setup screen while the answer is still on its way
        kodi.assert_playing()
        page.get_by_text("Your media is on the TV").wait_for(timeout=30000)
    wait_until(lambda: not port_open(link), 10, "the pairing server to stop")


@needs_phone
def test_losing_the_tv_after_it_accepted_is_no_failure(slow_pairing):
    kodi, relay, link = slow_pairing
    with phone.open_page(link, relay.browser_args()) as page:
        phone.fill_source(page, relay.folder)
        relay.delay = 1.5
        with page.expect_response("**/api/apply"):
            phone.send(page)
        relay.close()
        relay.cut = True
        page.get_by_role("heading", name="Look at the TV").wait_for(timeout=40000)
        assert "The TV has your folders" in phone.status(page)
        assert page.locator("#status.bad").count() == 0
    assert "Movies" in kodi.sources() or "movies" in kodi.sources()


@needs_phone
def test_phone_types_the_code_after_a_wrong_one(make_kodi, servers):
    server = servers("smb")
    kodi = make_kodi().start()
    shown = pairing_shown(kodi)
    with phone.open_page(shown["url"]) as page:
        phone.type_code(page, "ZZZZZZ")
        page.get_by_text("That code is not right").wait_for()
        phone.type_code(page, shown["code"])
        phone.fill_source(page, server.url("movies/"), USERNAME, "wrong")
        phone.send(page)
        page.get_by_text("refused that login").wait_for(timeout=20000)
        assert kodi.sources() == {}
        page.get_by_label("Password", exact=True).fill(PASSWORD)
        phone.send(page)
        page.get_by_text("Your media is on the TV").wait_for(timeout=20000)
    wait_mode(kodi, "ready", "restart")


@needs_phone
def test_five_wrong_codes_end_pairing(make_kodi):
    kodi = make_kodi().start()
    shown = pairing_shown(kodi)
    with phone.open_page(shown["url"]) as page:
        for left in (4, 3, 2, 1):
            phone.type_code(page, "ZZZZZZ")
            page.get_by_text(f"{left} tr").wait_for()
        phone.type_code(page, "ZZZZZZ")
        page.get_by_text("Too many wrong codes").wait_for()
    wait_until(lambda: not port_open(shown["url"]), 10, "the pairing server to stop")
    wait_until(lambda: setup_screen(kodi)["locked"], 5, "the TV to offer a new code")
    react(kodi, "Return")
    renewed = pairing_shown(kodi)
    assert renewed["code"] != shown["code"]


def test_open_share_on_the_network_takes_one_press(make_kodi, servers, count_presses):
    server = servers("smb", open=True)
    kodi = make_kodi().start()
    wait_until(lambda: kodi.condition("Integer.IsGreater(Container(200).NumItems,0)"), 30,
               "a folder found on the network")
    react(kodi, "Return")
    wait_mode(kodi, "ready")
    assert server.url() in kodi.sources().values()
    finish_setup(kodi)
    assert count_presses("open share found on the network", kodi) == 2


def test_not_now_is_remembered(make_kodi):
    kodi = make_kodi().start()
    wait_mode(kodi, "setup")
    react(kodi, "Down", "Return")
    wait_until(lambda: kodi.window()["label"] == "Home", 10, "the home screen")
    kodi.quit()
    kodi.start()
    time.sleep(5)
    assert kodi.window()["label"] == "Home"


def test_quit_while_the_setup_screen_is_open(make_kodi):
    kodi = make_kodi().start()
    pairing_shown(kodi)
    seconds, code = kodi.quit()
    assert code == 0
    assert seconds < 8
    assert "let's kill it" not in kodi.all_logs()


def test_home_shows_the_library_after_setup(make_kodi, servers, count_presses):
    """Estuary decides at load time whether the library is empty, so home has to be reloaded once."""
    kodi = make_kodi()
    server = servers("http")
    kodi.drop_in_inbox({"version": 1, "sources": [
        {"name": "Movies", "url": server.url("movies/"), "content": "movies"}]})
    kodi.start()
    wait_mode(kodi, "ready")
    wait_until(lambda: len(kodi.movies()) == 3, 20, "the library")
    react(kodi, "Down", "Return")  # go to the home screen
    play_from_home(kodi)
    kodi.assert_playing()
    count_presses("inbox profile, then by way of the home screen", kodi)


def test_home_fills_up_when_left_before_the_scan_ends(make_kodi, servers):
    server = servers("http")
    kodi = make_kodi()
    kodi.drop_in_inbox({"version": 1, "sources": [
        {"name": "Movies", "url": server.url("movies/"), "content": "movies"}]})
    server.delay = 0.7
    kodi.start()
    wait_mode(kodi, "progress", "ready")
    react(kodi, "BackSpace")
    wait_until(lambda: kodi.window()["label"] == "Home", 10, "the home screen")
    assert kodi.movies() == [], "the scan was too fast for this test"
    server.delay = 0
    wait_until(lambda: len(kodi.movies()) == 3, 30, "the library")
    time.sleep(4)
    assert kodi.label("Container(51).NumItems") == "3" and kodi.condition("Control.HasFocus(11)")

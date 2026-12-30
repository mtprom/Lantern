"""Profiles delivered as files: inbox, built in, refused, repeated."""
import os
import shutil
import time

import pytest

from conftest import PASSWORD, USERNAME
from harness.profiles import profile
from harness.screen import finish_setup, play_from_home, setup_screen, wait_dialog, wait_mode
from harness.util import REPO, wait_until

pytestmark = pytest.mark.addon
LOGIN = {"username": USERNAME, "password": PASSWORD}


def assert_no_trace(kodi, server_host):
    assert kodi.sources() == {}
    assert server_host not in kodi.passwords_xml()
    assert kodi.video_paths() == {}
    assert (kodi.state() or {}).get("applied", []) == []
    assert kodi.movies() == []


def wait_scanned(kodi, movies=3, timeout=30):
    return wait_until(lambda: len(kodi.movies()) == movies, timeout, f"{movies} movies in the library",
                      ignore=(OSError,))


@pytest.mark.parametrize("protocol", ["http", "dav", "smb", "nfs"])
def test_inbox_profile_to_playback(make_kodi, servers, count_presses, protocol):
    server = servers(protocol)
    kodi = make_kodi()
    kodi.drop_in_inbox(profile(server, **(LOGIN if protocol in ("dav", "smb") else {})))
    kodi.start()
    wait_mode(kodi, "ready", "restart", timeout=40)
    wait_until(lambda: not list(kodi.inbox.iterdir()), 5, "the used profile to be deleted")
    assert kodi.sources() == {"Movies": server.url("movies/")}
    content, _ = kodi.video_paths()[server.url("movies/")]
    assert content == "movies"
    finish_setup(kodi)
    wait_scanned(kodi)
    assert count_presses(f"profile in the inbox, {protocol}", kodi) <= 2


def test_tv_episodes_are_recognised(make_kodi, servers):
    server = servers("http")
    kodi = make_kodi()
    kodi.drop_in_inbox(profile(server, ("movies/", "movies"), ("tvshows/", "tvshows")))
    kodi.start()
    wait_scanned(kodi)
    wait_until(lambda: len(kodi.episodes()) == 2, 30, "2 episodes")


def test_built_in_profile_and_restart(make_kodi, servers, count_presses):
    server = servers("smb")
    kodi = make_kodi(baked_profile=profile(server, **LOGIN))
    kodi.start()
    finish_setup(kodi)
    wait_scanned(kodi)
    assert count_presses("built-in profile, smb", kodi) == 1
    kodi.quit()

    def snapshot():
        userdata = kodi.data / "userdata"
        files = {n: (userdata / n).read_text() for n in ("sources.xml", "passwords.xml")}
        return files, kodi.state()["applied"], kodi.video_paths()

    before = snapshot()
    kodi.start()
    time.sleep(4)
    assert kodi.window()["label"] == "Home"
    listed = [s["file"] for s in kodi.rpc("Files.GetSources", media="video")["sources"]]
    assert server.url("movies/") in listed
    assert len(kodi.movies()) == 3
    kodi.presses.clear()
    play_from_home(kodi)
    kodi.assert_playing()
    kodi.quit()
    assert snapshot() == before


def test_autoplay_needs_no_key_press(make_kodi, servers, count_presses):
    kodi = make_kodi()
    kodi.drop_in_inbox(profile(servers("http"), autoplay="first"))
    kodi.start()
    kodi.assert_playing(timeout=30)
    assert count_presses("profile with autoplay", kodi) == 0


@pytest.mark.parametrize("protocol", ["dav", "smb"])
def test_wrong_password_leaves_no_trace(make_kodi, servers, protocol):
    server = servers(protocol)
    kodi = make_kodi()
    kodi.drop_in_inbox(profile(server, username=USERNAME, password="wrong"))
    kodi.start()
    wait_until(lambda: not list(kodi.inbox.iterdir()), 30, "the profile to be refused")
    wait_until(lambda: "login" in setup_screen(kodi)["note"] or kodi.condition("Window.IsVisible(notification)"),
               10, "a message on the TV")
    wait_mode(kodi, "setup")
    assert_no_trace(kodi, server.host)


def test_unreachable_host_leaves_no_trace_and_is_retried(make_kodi, servers, lan):
    kodi = make_kodi()
    address = lan.address(10)  # what servers() will use, but nothing is there yet
    kodi.drop_in_inbox({"version": 1, "name": "", "sources": [
        {"name": "Movies", "url": f"smb://{address}/media/movies/", "content": "movies", **LOGIN}]})
    kodi.start()
    wait_until(lambda: "could not open Movies (unreachable)" in kodi.log(), 30, "the attempt to be logged")
    wait_mode(kodi, "setup")
    assert_no_trace(kodi, address)
    assert servers("smb").host == address
    wait_mode(kodi, "ready", "restart", timeout=45)


def test_one_bad_source_blocks_the_whole_profile(make_kodi, servers):
    server = servers("http")
    kodi = make_kodi()
    kodi.drop_in_inbox(profile(server, ("movies/", "movies"), ("missing/", "tvshows")))
    kodi.start()
    wait_until(lambda: not list(kodi.inbox.iterdir()), 30, "the profile to be refused")
    assert_no_trace(kodi, server.host)


@pytest.mark.parametrize("accept", [False, True], ids=["refused", "accepted"])
def test_untrusted_file_waits_for_confirmation(make_kodi, servers, count_presses, accept):
    server = servers("http")
    kodi = make_kodi()
    kodi.drop_in_inbox(profile(server), name="shared.untrusted.json")
    kodi.start(wait=False)
    wait_dialog(kodi, "Yes / No dialog", 40)
    time.sleep(3)
    assert kodi.window()["label"] == "Yes / No dialog"
    assert_no_trace(kodi, server.host)
    assert server.requests == [], "the server was contacted before the question was answered"
    if accept:
        kodi.press("Left", "Return")
        finish_setup(kodi)
        assert count_presses("file from another app", kodi) == 3
    else:
        kodi.press("Return")  # the preselected answer
        wait_until(lambda: not list(kodi.inbox.iterdir()), 10, "the file to be deleted")
        wait_mode(kodi, "setup", timeout=10)  # setting up by other means is still possible
        assert_no_trace(kodi, server.host)


def test_repeated_profile_changes_nothing(make_kodi, servers):
    wanted = profile(servers("http"))
    kodi = make_kodi()
    kodi.drop_in_inbox(wanted)
    kodi.start()
    wait_scanned(kodi)
    before = kodi.sources(), kodi.video_paths(), kodi.state()["applied"], kodi.movies()
    kodi.drop_in_inbox(wanted, name="again.json")
    wait_until(lambda: not list(kodi.inbox.iterdir()), 15, "the second copy to be used")
    time.sleep(3)
    assert (kodi.sources(), kodi.video_paths(), kodi.state()["applied"], kodi.movies()) == before


def test_unacceptable_profiles_are_dropped(make_kodi):
    kodi = make_kodi()
    kodi.inbox.mkdir(parents=True)
    fixtures = sorted((REPO / "tests/fixtures/profiles/refused").glob("*.json"))
    assert len(fixtures) > 10
    for path in fixtures:
        target = shutil.copy(path, kodi.inbox)
        os.utime(target, (0, 0))  # a damaged file is only given up once it has stopped changing
    kodi.start()
    wait_until(lambda: not list(kodi.inbox.iterdir()), 30, "every profile to be refused")
    assert_no_trace(kodi, "198.51.100.1")
    assert kodi.log().count("deleted inbox file") == len(fixtures)
    assert "secret" not in kodi.all_logs()


def test_existing_sources_are_kept(make_kodi, servers, lan):
    server = servers("http")
    kodi = make_kodi()
    mine = f"nfs://{lan.address(99)}/mine/"  # switched off
    (kodi.data / "userdata" / "sources.xml").write_text(
        "<sources><video><default pathversion='1'></default><source><name>Mine</name>"
        f"<path pathversion='1'>{mine}</path></source></video></sources>")
    kodi.start()
    time.sleep(4)
    assert kodi.window()["label"] == "Home", "someone who already has sources sees no first-run screen"
    kodi.drop_in_inbox(profile(server))
    wait_scanned(kodi)
    kodi.quit()
    assert kodi.sources() == {"Mine": mine, "Movies": server.url("movies/")}


def test_power_cut_during_the_scan(make_kodi, servers):
    server = servers("http")
    kodi = make_kodi()
    kodi.drop_in_inbox(profile(server))
    server.delay = 0.7
    kodi.start()
    wait_until(lambda: (kodi.state() or {}).get("phase") == "configured", 40, "the profile to be applied")
    kodi.kill()
    server.delay = 0
    kodi.start()
    wait_scanned(kodi)
    assert kodi.sources() == {"Movies": server.url("movies/")}

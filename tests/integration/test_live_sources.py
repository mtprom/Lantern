"""What patch 0200 (xbmcvfs.addSource) is for: sources and logins work in the running Kodi."""
import base64
import xml.etree.ElementTree as ET

import pytest

from conftest import PASSWORD, USERNAME
from harness import kodi as kodi_module
from harness.profiles import profile
from harness.screen import finish_setup, wait_mode
from harness.util import wait_until

pytestmark = pytest.mark.addon
LOGIN = {"username": USERNAME, "password": PASSWORD}


def listed(kodi, media="video"):
    return {s["label"]: s["file"] for s in kodi.rpc("Files.GetSources", media=media).get("sources", [])
            if not s["file"].startswith("addons://")}


def names(kodi, url):
    return {f["label"].rstrip("/") for f in kodi.rpc("Files.GetDirectory", directory=url, media="files")["files"]}


@pytest.mark.parametrize("protocol", ["dav", "smb"])
def test_login_works_without_a_restart(make_kodi, servers, protocol):
    server = servers(protocol)
    kodi = make_kodi().start()
    wait_mode(kodi, "setup")
    url = server.url("movies/")
    # The hard case: Kodi has read passwords.xml, and has been turned away by this server already.
    with pytest.raises(kodi_module.RpcError):
        kodi.rpc("Files.GetDirectory", directory=url, media="files")
    kodi.drop_in_inbox(profile(server, **LOGIN))
    wait_until(lambda: (kodi.state() or {}).get("phase") == "configured", 20, "the profile to be applied")
    assert listed(kodi) == {"Movies": url}
    assert len(names(kodi, url)) == 3
    assert wait_mode(kodi, "progress", "ready", "restart")["mode"] != "restart"
    wait_until(lambda: len(kodi.movies()) == 3, 30, "the library")
    finish_setup(kodi)
    assert kodi.restarts == 0
    assert "restart needed: False, sources visible now: True" in kodi.log()
    kodi.quit()
    assert "restored source entries" not in kodi.log()
    kodi.start()
    assert listed(kodi) == {"Movies": url} and len(names(kodi, url)) == 3


def test_new_password_replaces_the_old_one_at_once(make_kodi, servers):
    """The login in memory must change too, or the next scan fails until a restart."""
    server = servers("dav")
    kodi = make_kodi()
    kodi.drop_in_inbox(profile(server, **LOGIN))
    kodi.start()
    wait_until(lambda: len(kodi.movies()) == 3, 40, "the library")
    server.expected = "Basic " + base64.b64encode(f"{USERNAME}:changed".encode()).decode()
    with pytest.raises(kodi_module.RpcError):
        kodi.rpc("Files.GetDirectory", directory=server.url("movies/"), media="files")
    kodi.drop_in_inbox(profile(server, username=USERNAME, password="changed"), name="new.json")
    wait_until(lambda: len((kodi.state() or {})["applied"]) == 2, 20, "the new login to be applied")
    assert len(names(kodi, server.url("movies/"))) == 3
    assert listed(kodi) == {"Movies": server.url("movies/")} and kodi.restarts == 0


def test_music_and_equal_names(make_kodi, servers):
    server = servers("smb")
    kodi = make_kodi()
    first = profile(server, ("movies/", "movies"), **LOGIN)
    second = {"version": 1, "sources": [
        {"name": "Movies", "url": server.url("tvshows/"), "content": "tvshows", **LOGIN},
        {"name": "Songs", "url": server.url(), "content": "music", **LOGIN}]}
    kodi.drop_in_inbox(first, name="a.json")
    kodi.drop_in_inbox(second, name="b.json")
    kodi.start()
    wait_until(lambda: len((kodi.state() or {}).get("applied", [])) == 2, 40, "both profiles")
    assert listed(kodi) == {"Movies": server.url("movies/"), "Movies (2)": server.url("tvshows/")}
    assert listed(kodi, "music") == {"Songs": server.url()}
    kodi.quit()
    root = ET.fromstring((kodi.data / "userdata" / "sources.xml").read_text())
    assert len(root.findall("video/source")) == 2 and len(root.findall("music/source")) == 1


def test_a_source_removed_in_kodi_stays_removed(make_kodi, servers):
    server = servers("http")
    kodi = make_kodi()
    kodi.drop_in_inbox(profile(server))
    kodi.start()
    wait_until(lambda: len(kodi.movies()) == 3, 40, "the library")
    kodi.press("BackSpace")
    wait_until(lambda: kodi.window()["label"] == "Home", 10, "home")
    # What Kodi writes when the last source is removed; there is no remote procedure for removing one.
    (kodi.data / "userdata" / "sources.xml").write_text("<sources/>")
    kodi.quit()
    assert kodi.sources() == {}

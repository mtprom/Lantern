"""The harness and the media servers against stock Kodi, without the add-on."""
from urllib.parse import quote
from xml.sax.saxutils import escape

import pytest

from conftest import PASSWORD, USERNAME
from harness.media import MOVIES


def with_login(url):
    scheme, rest = url.split("://", 1)
    return f"{scheme}://{quote(USERNAME, safe='')}:{quote(PASSWORD, safe='')}@{rest}"


@pytest.mark.parametrize("protocol", ["http", "dav", "smb", "nfs"])
def test_stock_kodi_lists_and_plays(make_kodi, servers, protocol):
    kodi = make_kodi(with_addon=False)
    server = servers(protocol)
    url = server.url("movies/")
    if protocol in ("dav", "smb"):
        # The mechanism the profile contract relies on: a plain source URL plus passwords.xml. Kodi
        # looks entries up by scheme, host and first path segment; the port is not part of the key.
        first = "movies" if protocol == "dav" else "media"
        lookup = f"{protocol}://{server.host}/{first}"
        (kodi.data / "userdata" / "passwords.xml").write_text(
            '<passwords><path>'
            f'<from pathversion="1">{lookup}</from>'
            f'<to pathversion="1">{escape(with_login(url))}</to></path></passwords>')
    (kodi.data / "userdata" / "sources.xml").write_text(
        f"<sources><video><source><name>m</name><path>{escape(url)}</path></source></video></sources>")
    kodi.start()
    folders = kodi.rpc("Files.GetDirectory", directory=url, media="video")["files"]
    assert sorted(f["label"].rstrip("/") for f in folders) == sorted(f"{t} ({y})" for t, y in MOVIES)
    files = kodi.rpc("Files.GetDirectory", directory=folders[0]["file"], media="video")["files"]
    video = next(f["file"] for f in files if f["file"].endswith(".mkv"))
    kodi.rpc("Player.Open", item={"file": video})
    kodi.assert_playing()


def test_first_start_has_no_dialog_and_quits_quickly(make_kodi):
    kodi = make_kodi(with_addon=False).start()
    assert kodi.window()["label"] == "Home"
    kodi.press("Down")
    assert kodi.presses == ["Down"]
    seconds, code = kodi.quit()
    assert code == 0
    assert seconds < 10

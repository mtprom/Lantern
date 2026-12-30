import xml.etree.ElementTree as ET

import pytest
from lantern import apply, xmlstore
from lantern.profile import validate
from lantern.state import State


class FakePort:
    """An in-memory Kodi for the logic tests. The real port is exercised by the integration tests."""

    def __init__(self, tree, files=None):
        self.tree, self.files = tree, dict(files or {})
        self.content, self.settings = {}, {"screensaver.time": 3, "videolibrary.updateonstartup": False}
        self.fail_on, self.writes, self.live = None, 0, True
        self.scans = []    # a folder, or the kind of a whole library

    def _write(self, what):
        self.writes += 1
        if self.fail_on == what:
            self.fail_on = None
            raise OSError("disk full")

    def list_dir(self, url, username="", password=""):
        if url not in self.tree:
            raise apply.ProbeError("unreachable", url)
        return self.tree[url]

    def read_userdata(self, name):
        return self.files.get(name)

    def write_userdata(self, name, data):
        self._write(name)
        if data is None:
            self.files.pop(name, None)
        else:
            self.files[name] = data

    def get_content(self, url):
        return self.content.get(url)

    def set_content(self, url, content, scan=False):
        if scan:
            self.scans.append(url)
            return
        self._write("content " + content)
        self.content[url] = {"content": content}

    def restore_content(self, url, before):
        self.content.pop(url, None)
        if before:
            self.content[url] = before

    def get_setting(self, key):
        return self.settings[key]

    def set_setting(self, key, value):
        self._write(key)
        self.settings[key] = value

    def register_sources(self, entries):
        return False

    def credentials_live(self, *args):
        return self.live

    def sources_visible(self, urls):
        return False


MOVIES, SHOWS, SONGS = "smb://nas/movies/", "smb://nas/tv & <co>/", "dav://nas/songs/"
PROFILE = validate({"version": 1, "sources": [
    {"name": "Films & more", "url": MOVIES, "content": "movies", "username": "DOM\\bo:b", "password": "p@/;:<&é"},
    {"name": "Shows", "url": SHOWS, "content": "tvshows"}, {"name": "Songs", "url": SONGS, "content": "music"}],
    "settings": {"screensaver.time": 9, "videolibrary.updateonstartup": True}})
TREE = {MOVIES: ([], ["a.mkv"]), SHOWS: ([], []), SONGS: ([], [])}
OLD_SOURCES = b"""<sources><!-- mine --><programs><default pathversion="1"/></programs><video><default pathversion="1"/>
<source><name>Shows</name><path pathversion="1">/old/</path><thumbnail>x.png</thumbnail></source></video><custom a="b"/></sources>"""


def sections(data):
    root = ET.fromstring(data)
    return {s.tag: [(x.findtext("name"), x.findtext("path")) for x in s.findall("source")] for s in root}


def run(port, profile=PROFILE):
    return apply.apply_plan(apply.make_plan(profile, port), port)


def test_apply_merges_and_is_idempotent():
    port = FakePort(TREE, {"sources.xml": OLD_SOURCES})
    result = run(port)
    assert result.changed and not result.needs_restart
    assert result.folders == (("video", MOVIES), ("video", SHOWS), ("music", SONGS))
    assert result.bound == ((MOVIES, "movies"), (SHOWS, "tvshows"))
    text = port.files["sources.xml"]
    got = sections(text)
    assert got["video"] == [("Shows", "/old/"), ("Films & more", MOVIES), ("Shows (2)", SHOWS)]
    assert got["music"] == [("Songs", SONGS)]
    assert b"<!-- mine -->" in text and b"<custom" in text and b"x.png" in text
    path = ET.fromstring(port.files["passwords.xml"]).find("path")
    assert path.findtext("from") == "smb://nas/movies"
    assert path.findtext("to") == "smb://DOM;bo%3Ab:p%40%2F%3B%3A%3C%26%C3%A9@nas/movies"
    before, port.writes = dict(port.files), 0
    again = run(port)
    assert not again.changed and not again.bound and port.writes == 0 and port.files == before


@pytest.mark.parametrize("fail_on", ["sources.xml", "passwords.xml", "content movies", "content tvshows",
                                     "screensaver.time", "videolibrary.updateonstartup"])
def test_rollback(fail_on):
    port = FakePort(TREE, {"sources.xml": OLD_SOURCES})
    port.content[MOVIES] = {"content": "musicvideos"}
    before = (dict(port.files), dict(port.content), dict(port.settings))
    port.fail_on = fail_on
    with pytest.raises(apply.ApplyError) as err:
        run(port)
    assert (port.files, port.content, port.settings) == before
    assert "p@/" not in str(err.value)


def test_a_failed_probe_writes_nothing_and_names_the_source():
    tree = dict(TREE)
    del tree[SHOWS]
    port = FakePort(tree)
    with pytest.raises(apply.ApplyError) as err:
        run(port)
    assert port.writes == 0 and err.value.problems == [("Shows", "unreachable")] and err.value.retryable


def test_unreadable_existing_file_is_set_aside():
    port = FakePort(TREE, {"sources.xml": b"<sources><video>"})
    run(port)
    assert port.files["sources.xml.lantern-backup"] == b"<sources><video>"
    assert ("Songs", SONGS) in sections(port.files["sources.xml"])["music"]


def test_changed_password_replaces_the_old_entry():
    old = xmlstore.merge_passwords(None, [(MOVIES, "a", "b"), ("smb://other/x/", "c", "d")])
    root = ET.fromstring(xmlstore.merge_passwords(old, [(MOVIES, "a", "new")]))
    assert [p.findtext("to") for p in root] == ["smb://a:new@nas/movies", "smb://c:d@other/x"]


def test_reassert_after_kodi_rewrote_the_files():
    port = FakePort(TREE)
    plan = apply.make_plan(PROFILE, port)
    apply.apply_plan(plan, port)
    port.files["sources.xml"] = OLD_SOURCES
    assert apply.reassert(plan, port)
    assert ("Songs", SONGS) in sections(port.files["sources.xml"])["music"]
    assert not apply.reassert(plan, port)


def test_mixed_source_binds_video_and_music():
    root = "smb://nas/media/"
    port = FakePort({root: (["Movies", "Music"], []), root + "Movies/": ([], []), root + "Music/": ([], [])})
    result = run(port, validate({"version": 1, "sources": [{"name": "NAS", "url": root, "content": "mixed"}]}))
    assert result.folders == (("video", root + "Movies/"), ("music", root + "Music/"))
    got = sections(port.files["sources.xml"])
    assert got == {"video": [("NAS", root)], "music": [("Music", root + "Music/")]}
    assert "passwords.xml" not in port.files


def test_state_round_trip_and_damage(tmp_path):
    path = str(tmp_path / "d" / "state.json")
    state = State(path)
    assert (state.phase, state.dismissed) == ("new", False)
    state.follow = [MOVIES]
    state.record("abc")
    state.record("abc")
    again = State(path)
    assert (again.phase, again.applied, again.follow) == ("configured", ["abc"], [MOVIES])
    for junk in ("", "[]", "{", '{"version":1,"applied":5}'):
        (tmp_path / "d" / "state.json").write_text(junk)
        assert State(path).phase == "new"

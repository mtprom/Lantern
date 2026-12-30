"""home.py against stand-ins for xbmc: which copy becomes the default, what is remembered, and what happens when things fail."""
import importlib
import json
import sqlite3
import sys
import time
import types

import pytest
from test_probe import element, matroska

MODULES = ("lantern.kodiport", "lantern.ui", "lantern.home")
SCHEMA = """
CREATE TABLE path (idPath INTEGER PRIMARY KEY, strPath TEXT); CREATE TABLE files (idFile INTEGER PRIMARY KEY, idPath, strFilename, playCount, lastPlayed);
CREATE TABLE movie (idMovie INTEGER PRIMARY KEY, idFile); CREATE TABLE videoversion (idFile INTEGER PRIMARY KEY, idMedia, media_type, itemType);
CREATE TABLE bookmark (idFile, timeInSeconds, type);
CREATE TABLE streamdetails (idFile, iStreamType, iVideoWidth, iVideoHeight, strSubtitleLanguage);
"""


def mkv(width, height, *languages):
    size = element(b"\xe0", element(b"\xb0", width.to_bytes(2, "big")) + element(b"\xba", height.to_bytes(2, "big")))
    tracks = [element(b"\x83", b"\x01") + size] + [element(b"\x83", b"\x11") + element(b"\x22\xb5\x9c", lang.encode()) for lang in languages]
    return matroska(element(b"\x16\x54\xae\x6b", b"".join(element(b"\xae", t) for t in tracks)))


class World:
    """A library in SQLite, files in a dictionary, and Kodi's side of both."""

    def __init__(self, folder):
        self.folder, self.files, self.true, self.skin = folder, {}, set(), {}
        self.opened, self.listed, self.dead, self.asked, self.moves = [], [], set(), [], True
        self.answers = {"VideoLibrary.GetMovies": {}, "VideoLibrary.GetTVShows": {}}
        self.db = sqlite3.connect(folder / "MyVideos150.db")
        self.db.executescript(SCHEMA)

    def film(self, number, *copies, default=0):
        """copies: (path, contents of the file). The first is the default, unless told otherwise."""
        idents = []
        for path, data in copies:
            self.files[path] = data
            folder, _, name = path.rpartition("/")
            if path.startswith(("stack://", "plugin://")):  # CVideoDatabase::SplitPath
                folder, name = folder if path.startswith("plugin") else "/stacks", path
            place = self.db.execute("INSERT INTO path (strPath) VALUES (?)", (folder + "/",)).lastrowid
            ident = self.db.execute("INSERT INTO files (idPath, strFilename) VALUES (?, ?)", (place, name)).lastrowid
            self.db.execute("INSERT INTO videoversion VALUES (?, ?, 'movie', 1)", (ident, number))
            idents.append(ident)
        self.db.execute("INSERT OR IGNORE INTO movie VALUES (?, ?)", (number, idents[default]))
        self.db.commit()
        return idents

    def play(self, ident, when, position=0, count=None):
        self.db.execute("UPDATE files SET lastPlayed = ?, playCount = ? WHERE idFile = ?", (when, count, ident))
        self.db.execute("DELETE FROM bookmark WHERE idFile = ?", (ident,))
        if position:
            self.db.execute("INSERT INTO bookmark VALUES (?, ?, 1)", (ident, position))
        self.db.commit()

    def set_default(self, film, ident):
        if not self.moves:
            return False
        self.db.execute("UPDATE movie SET idFile = ? WHERE idMovie = ?", (ident, film))
        self.db.commit()
        return True

    def default(self, film):
        return self.db.execute("SELECT idFile FROM movie WHERE idMovie = ?", (film,)).fetchone()[0]


class File:
    world = None

    def __init__(self, path):
        self.data, self.at = self.world.files.get(path, b""), 0
        self.world.opened.append(path)

    def size(self):
        return len(self.data)

    def seek(self, offset, whence):
        self.at = offset

    def readBytes(self, size):
        return bytearray(self.data[self.at:self.at + size])

    def close(self):
        pass


@pytest.fixture
def world(monkeypatch, tmp_path):
    world = World(tmp_path)

    def execute(request):
        request = json.loads(request)
        world.asked.append(request["method"])
        answer = world.answers[request["method"]]
        return json.dumps({"result": answer(request["params"]) if callable(answer) else answer})

    def run(command, wait=False):
        name, _, value = command.partition("(")[2][:-1].partition(",")
        world.skin[name] = value[1:-1]

    def listdir(folder):
        world.listed.append(folder)
        return [], [f[len(folder):] for f in world.files if f.startswith(folder) and "/" not in f[len(folder):]]
    File.world = world
    xbmc = types.SimpleNamespace(
        LOGINFO=1, LOGERROR=4, LOGWARNING=3, log=lambda *a: None, executeJSONRPC=execute, sleep=lambda ms: None, executebuiltin=run,
        getCondVisibility=lambda text: text in world.true, getInfoLabel=lambda name: world.skin.get(name[len("Skin.String("):-1], ""),
        setDefaultVideoVersion=world.set_default)
    addon = types.SimpleNamespace(getLocalizedString=lambda ident: "%d min" if ident == 30105 else "words", getAddonInfo=lambda name: "")
    vfs = types.SimpleNamespace(translatePath=lambda path: str(tmp_path), listdir=listdir, File=File)
    for name, module in (("xbmc", xbmc), ("xbmcgui", types.SimpleNamespace(WindowXML=object, ACTION_PREVIOUS_MENU=10, ACTION_NAV_BACK=92)), ("xbmcvfs", vfs),
                         ("xbmcaddon", types.SimpleNamespace(Addon=lambda ident: addon))):
        monkeypatch.setitem(sys.modules, name, module)
    for name in MODULES:
        monkeypatch.delitem(sys.modules, name, raising=False)
    world.port, _, world.module = (importlib.import_module(name) for name in MODULES)
    monkeypatch.setattr(world.module.netcheck, "reachable", lambda url: not any(url.startswith(d) for d in world.dead))
    world.xbmc = xbmc
    world.new = lambda: world.module.Home(world.port.KodiPort(), str(tmp_path))
    world.home = world.new()
    yield world
    for name in MODULES:
        sys.modules.pop(name, None)


def scan(world, home=None):
    """What happens after a scan, without the pauses."""
    home = home or world.home
    home.notice("VideoLibrary.OnScanFinished")
    home._due = 0.0
    home.tick()


THREE = (("/a/Film 720p.mkv", mkv(1280, 720, "eng")), ("/b/Film.mkv", mkv(1920, 1080)), ("/c/Film.mkv", mkv(1920, 1080, "ger", "eng")))


def test_the_best_copy_becomes_the_default(world):
    copies = world.film(1, *THREE)
    scan(world)
    assert world.default(1) == copies[2]


def test_files_are_looked_at_once(world):
    world.film(1, *THREE)
    scan(world)
    opened = len(world.opened)
    scan(world)
    scan(world, world.new())
    assert opened == 3 == len(world.opened)


def test_the_copy_that_was_stopped_is_the_default(world):
    copies = world.film(1, *THREE)
    scan(world)
    world.play(copies[0], "2026-01-01 20:00:00", position=600)
    world.home.notice("Player.OnStop")
    world.home._due = 0.0
    world.home.tick()
    assert world.default(1) == copies[0]
    scan(world)
    world.play(copies[0], "2026-01-01 21:00:00", count=1)  # finished: the title stays watched
    scan(world)
    assert world.default(1) == copies[0]
    world.play(copies[0], None)  # marked as not watched
    scan(world)
    assert world.default(1) == copies[2]


def test_the_copy_played_last_wins_over_one_stopped_before(world):
    copies = world.film(1, *THREE)
    world.play(copies[0], "2026-01-01 20:00:00", position=600)
    world.play(copies[1], "2026-01-02 20:00:00", count=1)
    world.play(copies[2], "2026-01-03 20:00:00")  # opened for a moment: Kodi keeps no position
    scan(world)
    assert world.default(1) == copies[1]


def test_a_choice_by_hand_stays(world):
    copies = world.film(1, *THREE)
    scan(world)
    world.set_default(1, copies[1])
    scan(world)
    scan(world, world.new())
    assert world.default(1) == copies[1]
    world.play(copies[0], "2026-01-01 20:00:00", position=600)  # until another copy is played
    scan(world)
    assert world.default(1) == copies[0]
    world.set_default(1, copies[1])
    scan(world)
    assert world.default(1) == copies[1]


def test_a_choice_by_hand_survives_a_new_copy(world):
    copies = world.film(1, *THREE)
    scan(world)
    world.set_default(1, copies[1])
    scan(world)
    new = world.film(1, ("/d/Film.mkv", mkv(1920, 1080, "eng")))
    world.set_default(1, new[0])  # what Kodi does if "new versions are default" is on
    scan(world)
    assert world.default(1) == copies[1]


def test_a_better_copy_is_taken_when_it_arrives(world):
    copies = world.film(1, *THREE[:2])
    scan(world)
    assert world.default(1) == copies[1]
    new = world.film(1, THREE[2])
    scan(world)
    assert world.default(1) == new[0]


def test_the_default_was_removed(world):
    """Kodi makes another copy the default. That is not a choice by hand."""
    copies = world.film(1, *THREE, ("/d/Film.mkv", mkv(1920, 1080, "eng")))
    scan(world)
    assert world.default(1) == copies[2]
    world.db.execute("DELETE FROM videoversion WHERE idFile = ?", (copies[2],))
    world.set_default(1, copies[0])
    scan(world)
    assert world.default(1) == copies[3]


def test_a_choice_by_hand_survives_a_refresh(world):
    """Kodi gives a film that it looks up again a new number."""
    copies = world.film(1, *THREE)
    scan(world)
    world.set_default(1, copies[1])
    scan(world)
    world.db.executescript("UPDATE movie SET idMovie = 7; UPDATE videoversion SET idMedia = 7")
    world.set_default(7, copies[0])
    world.film(1, *[("/x" + path, data) for path, data in THREE])
    scan(world, world.new())
    assert world.default(7) == copies[0]  # changed by hand once more while nobody looked
    world.film(7, ("/0/Film.mkv", mkv(1920, 1080, "eng")))
    scan(world)
    assert world.default(7) == copies[0] and world.default(1) != copies[0]


def test_another_film_under_the_same_number(world):
    world.film(1, *THREE)
    scan(world)
    world.db.executescript("DELETE FROM movie; DELETE FROM videoversion")
    copies = world.film(1, ("/x/Other 720p.mkv", mkv(1280, 720)), ("/x/Other.mkv", mkv(1920, 1080)))
    scan(world)
    assert world.default(1) == copies[1]


def test_a_server_that_is_off(world, monkeypatch):
    far = [("smb://nas/" + str(n) + path, data) for n, (path, data) in enumerate(THREE)]
    copies = world.film(1, *far)
    near = world.film(2, *THREE)
    world.dead.add("smb://nas")
    asked = []
    reachable = world.module.netcheck.reachable
    monkeypatch.setattr(world.module.netcheck, "reachable", lambda url: asked.append(url) or reachable(url))
    scan(world)
    assert world.default(1) == copies[0] and world.default(2) == near[2]
    assert len(asked) == 1 and not [f for f in world.opened + world.listed if f.startswith("smb:")]
    assert not [p for p in world.home._known["copies"] if p.startswith("smb:")]
    world.home.tick()
    assert len(asked) == 1  # not again soon
    world.dead.clear()
    world.home._failed.clear()
    world.home._choose_at = 0.0
    world.home.tick()
    assert world.default(1) == copies[2]


def test_a_file_that_does_not_open_is_not_a_file_without_subtitles(world):
    copies = world.film(1, *THREE)
    world.files["/c/Film.mkv"] = b""
    scan(world)
    assert world.default(1) == copies[0] and "/c/Film.mkv" not in world.home._known["copies"]
    del world.files["/c/Film.mkv"]  # now the folder is empty too
    world.home._failed.clear()
    assert world.home.inspect("/c/Film.mkv")[1] is False
    world.files.update([THREE[2]])
    scan(world)
    assert world.default(1) == copies[2]


def test_a_broken_file_is_an_answer(world):
    copies = world.film(1, ("/a/Film 720p.mkv", mkv(1280, 720)), ("/b/Film 1080p.mkv", mkv(1920, 1080)[:40]))
    scan(world)
    assert world.default(1) == copies[1]


def test_what_kodi_learned_later_counts(world):
    copies = world.film(1, ("/a/Film 1080p.mp4", b"x"), ("/b/Film 1080p.mp4", b"x"))
    scan(world)
    assert world.default(1) == copies[0]
    world.db.executemany("INSERT INTO streamdetails VALUES (?, ?, ?, ?, ?)", [(copies[1], 0, 1920, 1080, None), (copies[1], 2, None, None, "eng")])
    world.db.commit()
    scan(world)
    assert world.default(1) == copies[1]
    assert world.home.inspect("/b/Film 1080p.mp4")[0][1:4] == (1920, 1080, ["eng"])


def test_subtitles_next_to_the_film(world):
    copies = world.film(1, ("http://nas/a/A%20film%201080p.mp4", b"x"), ("http://nas/b/A%20film%201080p.mp4", b"x"))
    world.files["http://nas/b/A%20film%201080p.en.srt"] = b"x"
    scan(world)
    assert world.default(1) == copies[1]


def test_odd_addresses(world):
    disc = "bluray://udf%3a%2f%2f%252fd%252fFilm%25201080p.iso%2f/BDMV/PLAYLIST/00800.mpls"
    copies = world.film(1, ("stack:///s/Film cd1.avi , /s/Film cd2.avi", b""), ("plugin://video/x", b""), (disc, b""))
    world.files.update({"/s/Film cd1.avi": b"x", "/d/Film 1080p.iso": b"x"})
    scan(world)
    assert world.default(1) == copies[2]


def test_nothing_is_noted_if_kodi_refuses(world):
    copies = world.film(1, *THREE)
    world.moves = False
    scan(world)
    assert world.default(1) == copies[0]
    world.moves = True
    scan(world)
    assert world.default(1) == copies[2]
    del world.xbmc.setDefaultVideoVersion  # a Kodi without the patch
    world.set_default(1, copies[0])
    scan(world, world.new())


def test_not_during_a_video_or_a_scan(world):
    copies = world.film(1, *THREE)
    for busy in ("Player.HasVideo", "Library.IsScanningVideo"):
        world.true = {busy}
        scan(world)
        assert world.default(1) == copies[0] and not world.opened
    world.true = {"Player.HasMedia"}  # music
    world.home.tick()
    assert world.default(1) == copies[2]


def test_long_work_goes_on_in_the_next_tick(world, monkeypatch):
    world.film(1, *THREE)
    copies = world.film(2, *[("/2" + path, data) for path, data in THREE])
    monkeypatch.setattr(world.module, "LOOK_SECONDS", -1)
    scan(world)
    assert not world.opened
    monkeypatch.setattr(world.module, "LOOK_SECONDS", 2)
    world.home.tick()
    assert world.default(2) == copies[2]


def test_no_library_file(world):
    world.db.close()
    (world.folder / "MyVideos150.db").unlink()
    scan(world)  # the library is in MySQL
    assert world.asked and world.home.inspect("/nowhere/x.mkv") == (world.module.versions.Copy("/nowhere/x.mkv", 0, 0, None, []), False)


@pytest.mark.parametrize("content", [b"", b"[]", b'{"copies": {"/a": [1, 2]}, "chosen": {}}', b'{"copies": {}, "chosen": {"1": [2, 3]}}'])
def test_a_damaged_or_older_memory(world, content):
    (world.folder / "copies.json").write_bytes(content)
    assert world.new()._known == {"copies": {}, "chosen": {}, "removed": {}}


# The row

def series(world, *rows):
    world.answers["VideoLibrary.GetTVShows"] = {"tvshows": [
        {"tvshowid": 1, "title": "Show", "year": 2010, "uniqueid": {}, "lastplayed": "2026-01-01 20:00:00", "watchedepisodes": 1, "episode": len(rows)}]}
    world.answers["VideoLibrary.GetEpisodes"] = {"episodes": [
        {"episodeid": n, "season": 1, "episode": episode, "title": "T", "showtitle": 'A "Show"', "playcount": int(bool(played)), "lastplayed": played,
         "resume": {"position": 0, "total": 0}, "runtime": 60, "file": file} for n, (episode, file, played) in enumerate(rows)]}
    world.answers["VideoLibrary.GetEpisodeDetails"] = lambda p: {"episodedetails": {"episodeid": p["episodeid"], "art": {"thumb": "image://t/"}}}


def test_the_row_is_written_and_cleared(world):
    series(world, (1, "/a/S01E01.mkv", "2026-01-01 20:00:00"), (2, "/a/S01E02.mkv", ""))
    scan(world)
    assert world.skin["cw.1.path"] == "/a/S01E02.mkv" and world.skin["cw.1.title"] == 'A \\"Show\\"' and world.skin["cw.1.art"] == "image://t/"
    world.answers["VideoLibrary.GetTVShows"] = {}
    scan(world)
    assert not world.skin["cw.1.path"]


def test_a_failure_is_tried_again(world):
    def fails(params):
        raise RuntimeError("locked")
    series(world, (1, "/a/S01E01.mkv", "2026-01-01 20:00:00"), (2, "/a/S01E02.mkv", ""))
    good = world.answers["VideoLibrary.GetEpisodes"]
    world.answers["VideoLibrary.GetEpisodes"] = fails
    with pytest.raises(RuntimeError):
        world.home.tick()
    assert world.home._due > time.monotonic()
    world.answers["VideoLibrary.GetEpisodes"] = good
    world.home._due = 0.0
    world.home.tick()
    assert world.skin["cw.1.path"] == "/a/S01E02.mkv"


def test_many_notices_do_not_starve_or_flood_the_row(world, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(world.module.time, "monotonic", lambda: clock[0])
    world.true = {"Library.IsScanningVideo"}
    world.home.tick()
    before = len(world.asked)
    for _ in range(600):  # a minute of a scan
        clock[0] += 0.1
        world.home.notice("VideoLibrary.OnUpdate")
        world.home.tick()
    looks = (len(world.asked) - before) / 2
    assert 3 <= looks <= 7
    clock[0] += 0.1
    world.home.notice("Player.OnStop")
    clock[0] += 1.1
    before = len(world.asked)
    world.home.tick()
    assert len(world.asked) > before  # a video that stops is not kept waiting


def row_of(*films):
    """What VideoLibrary.GetMovies answers: (title, when it was last played)."""
    return {"movies": [{"movieid": n, "title": title, "year": 2020, "file": "/films/%s.mkv" % title, "lastplayed": when,
                        "resume": {"position": 600, "total": 5400}} for n, (title, when) in enumerate(films)]}


def titles(world, home=None):
    home = home or world.home
    home.notice("Player.OnStop")
    home._due = 0.0
    home.tick()
    return [world.skin.get("cw.%d.title" % n) for n in (1, 2, 3) if world.skin.get("cw.%d.title" % n)]


def test_removing_a_title(world):
    world.answers["VideoLibrary.GetMovies"] = row_of(("One", "2026-01-03 20:00:00"), ("Two", "2026-01-02 20:00:00"))
    assert titles(world) == ["One", "Two"]
    assert world.home.remove("/films/One.mkv") == "One"
    assert world.skin["cw.1.title"] == "Two" and not world.skin.get("cw.2.title")  # at once
    assert world.home.remove("/films/One.mkv") is None is world.home.remove("")
    assert titles(world) == ["Two"] == titles(world, world.new())  # after a restart too
    world.answers["VideoLibrary.GetMovies"] = row_of(("Two", "2026-01-02 20:00:00"), ("One", "2026-01-04 20:00:00"))
    assert titles(world) == ["One", "Two"]  # played again


@pytest.fixture
def screen(world, monkeypatch):
    there = types.SimpleNamespace(properties={"row": "50", "first": "50"}, focus="11", done=[])
    window = types.SimpleNamespace(getProperty=lambda name: there.properties.get(name, ""), setProperty=there.properties.__setitem__)
    monkeypatch.setattr(sys.modules["xbmcgui"], "Window", lambda ident: window, raising=False)
    monkeypatch.setattr(world.xbmc, "getInfoLabel", lambda name: there.focus)
    monkeypatch.setattr(world.xbmc, "executebuiltin", there.done.append)
    world.true.add("Window.IsActive(home) + !System.HasModalDialog")
    return there


ROW_50, ROW_51 = "!String.IsEmpty(Skin.String(cw.1.path))", "Library.HasContent(movies)"


@pytest.mark.parametrize("focus", ["0", "50", "12"])
def test_the_last_card_goes_while_it_is_selected(world, screen, focus):
    world.true.add(ROW_51)
    screen.focus = focus
    world.home.steady()
    assert screen.properties["row"] == "51" and screen.done == ["SetFocus(11)"]
    world.true.remove(ROW_51)
    world.home.steady()
    assert screen.properties["row"] == "" and screen.done[-1] == "SetFocus(15)"


def test_the_first_card_arrives(world, screen):
    screen.properties.update(row="51", first="51")
    world.true |= {ROW_50, ROW_51, "Control.HasFocus(51) | Control.HasFocus(52)", "Control.HasFocus(51)"}
    world.home.steady()
    assert screen.properties["row"] == "51" and screen.done == ["SetFocus(51)"]  # someone is in that row
    screen.properties["first"] = "51"
    world.true.remove("Control.HasFocus(51) | Control.HasFocus(52)")
    world.home.steady()
    assert screen.properties["row"] == "50"


def test_other_windows_are_left_alone(world, screen):
    world.true.clear()
    screen.focus = "0"
    world.home.steady()
    assert screen.properties["row"] == "50" and not screen.done


def test_a_row_scrolls_back_when_one_comes_above_it(world, screen):
    screen.properties.update(row="52", first="51")
    screen.focus = "52"
    world.true |= {ROW_50, ROW_51, "Library.HasContent(tvshows)", "Control.HasFocus(51) | Control.HasFocus(52)"}
    world.home.steady()
    world.home.steady()
    assert screen.properties["row"] == "52" and screen.done == ["SetFocus(52)"]

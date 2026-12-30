"""The modules that import Kodi's, against stand-ins for xbmc: what they ask of Kodi, and what the service does at the start."""
import importlib
import json
import os
import re
import sqlite3
import sys
import types

import pytest
from conftest import ADDON
from lantern import apply, profile

STRINGS = dict(re.findall(r'msgctxt "#(\d+)"\nmsgid "(.*)"',
                          (ADDON / "resources/language/resource.language.en_gb/strings.po").read_text()))


MODULES = ("lantern.kodiport", "lantern.ui", "lantern.service")


class Window:
    """xbmcgui.WindowXML and xbmcgui.Window."""
    properties, closed = None, False

    def __new__(cls, *args, **kwargs):
        return object.__new__(cls)

    def __init__(self, *args):
        self.properties = {}

    def setProperty(self, name, value):
        self.properties[name] = value

    def setFocusId(self, control):
        self.focus = control

    def getFocusId(self):
        return self.focus

    def close(self):
        self.closed = True


class Monitor:
    def abortRequested(self):
        return False

    def waitForAbort(self, seconds=0):
        return False


@pytest.fixture
def kodi(monkeypatch, tmp_path):
    """Fake modules. kodi.calls lists the JSON-RPC requests, kodi.answers maps a method to its reply, kodi.true holds the conditions that
    are met, kodi.yes is what a person answers and kodi.run the built-in commands."""
    fake = types.SimpleNamespace(calls=[], answers={}, sources=[], run=[], true=set(), yes=False, asked=[], userdata=tmp_path)

    def execute(request):
        request = json.loads(request)
        fake.calls.append((request["method"], request["params"]))
        answer = fake.answers.get(request["method"], {"result": True})
        return json.dumps(answer(request["params"]) if callable(answer) else answer)

    def ask(heading, message, **labels):
        fake.asked.append(message)
        return fake.yes

    def listing(url):
        return ([], ["A film.mkv"]) if url.startswith("dav://nas/") else ([], [])
    xbmc = types.SimpleNamespace(
        LOGINFO=1, LOGERROR=4, LOGWARNING=3, log=lambda *a: None, executeJSONRPC=execute, Monitor=Monitor, sleep=lambda ms: None,
        getCondVisibility=lambda text: text in fake.true, getInfoLabel=lambda name: "Lantern", getUserAgent=lambda: "Lantern/1",
        executebuiltin=lambda command, wait=False: fake.run.append(command))
    addon = types.SimpleNamespace(getLocalizedString=lambda ident: STRINGS[str(ident)],
                                  getAddonInfo=lambda name: str(tmp_path / "addon_data"))
    dialog = types.SimpleNamespace(yesno=ask, notification=lambda *a, **k: None)
    gui = types.SimpleNamespace(WindowXML=Window, Window=Window, Dialog=lambda: dialog, ACTION_PREVIOUS_MENU=10, ACTION_NAV_BACK=92)
    vfs = types.SimpleNamespace(translatePath=lambda path: re.sub(r"special://\w+", str(tmp_path), path), listdir=listing,
                                exists=lambda path: False, addSource=lambda *entry: fake.sources.append(entry) or True)
    for name, module in (("xbmc", xbmc), ("xbmcgui", gui), ("xbmcvfs", vfs),
                         ("xbmcaddon", types.SimpleNamespace(Addon=lambda ident: addon))):
        monkeypatch.setitem(sys.modules, name, module)
    for name in MODULES:
        monkeypatch.delitem(sys.modules, name, raising=False)
    kodiport, ui, service = (importlib.import_module(name) for name in MODULES)
    fake.port, fake.ui, fake.vfs, fake.service = kodiport.KodiPort(), ui, vfs, service
    fake.answers["Settings.GetSettingValue"] = {"result": {"value": "metadata.mine"}}
    fake.answers["Addons.GetAddonDetails"] = {"result": {"addon": {"enabled": True}}}
    fake.answers["Files.GetSources"] = {"result": {}}
    yield fake
    for name in MODULES:
        sys.modules.pop(name, None)


def video_database(kodi, files, linked):
    """The tables the port reads; linked maps the number of a file to the film it belongs to."""
    db = sqlite3.connect(kodi.userdata / "MyVideos137.db")
    db.executescript("CREATE TABLE path (idPath, strPath, strContent, strScraper, exclude); CREATE TABLE files (idFile, idPath, strFilename);"
                     "CREATE TABLE movie (idMovie, idFile); CREATE TABLE episode (idEpisode, idFile, idShow); CREATE TABLE musicvideo (idFile);"
                     "CREATE TABLE videoversion (idFile); CREATE TABLE uniqueid (media_id, media_type, value, type);")
    db.execute("INSERT INTO path VALUES (1, 'http://nas/f%c3%bcr/', 'movies', 'metadata.old', 0)")
    db.executemany("INSERT INTO files VALUES (?, 1, ?)", files)
    db.executemany("INSERT INTO movie VALUES (?, ?)", [(film, file) for file, film in linked.items()])
    db.commit()
    return db


@pytest.mark.parametrize("problems,expected", [
    ([("Movies", "login")], "Not added: Movies. That login was refused, or one is needed."),
    ([("Movies", "tls"), ("Shows", "notfound"), ("Clips", "tls")],
     "Not added: Movies, Clips. The security certificate of that server is not trusted."),
    ([("Movies", "unreachable")], "Movies: the TV cannot reach the server yet. It keeps trying."),
    ([], "A setup file could not be used: The settings could not be saved. Nothing was changed."),
])
def test_problems_in_plain_words(kodi, problems, expected):
    assert kodi.ui.explain(apply.ApplyError("could not open Movies (login)", problems)) == expected


def test_a_bad_file_says_why(kodi):
    said = kodi.ui.explain(profile.ProfileError("the profile is not valid JSON"))
    assert said == "A setup file could not be used: the profile is not valid JSON"


def test_content_is_set_with_the_scraper_of_the_user(kodi):
    kodi.answers["Addons.GetAddonDetails"] = lambda p: {"result": {"addon": {"enabled": p["addonid"] == "metadata.mine"}}}
    kodi.port.set_content("smb://nas/films/", "movies")
    assert kodi.calls[-1] == ("VideoLibrary.SetSourceContent",
                              {"path": "smb://nas/films/", "content": "movies", "scraperid": "metadata.mine", "refresh": False})


def test_other_errors_of_set_content_are_not_hidden(kodi):
    kodi.answers["VideoLibrary.SetSourceContent"] = {"error": {"code": -32098, "message": "no scraper"}}
    with pytest.raises(Exception, match="no scraper"):
        kodi.port.set_content("smb://nas/films/", "movies")


def test_sources_go_to_the_running_kodi_when_it_can(kodi):
    entries = [("video", "Films", "smb://nas/films/", "u", "p"), ("music", "Songs", "dav://nas/songs/", "", "")]
    assert kodi.port.register_sources(entries) is True and kodi.sources == entries
    del kodi.vfs.addSource
    assert kodi.port.register_sources(entries) is False


def test_content_is_put_back(kodi):
    video_database(kodi, [], {})
    url = "http://nas/f%c3%bcr/"
    before = kodi.port.get_content(url)
    assert before == {"content": "movies", "scraper": "metadata.old"} and kodi.port.get_content("http://nas/") is None
    kodi.port.restore_content(url, before)
    kodi.port.restore_content(url, None)
    assert [params for _, params in kodi.calls] == [
        {"path": url, "content": "movies", "scraperid": "metadata.old"}, {"path": url, "content": "none"}]


def test_files_without_a_title(kodi):
    video_database(kodi, [(1, "a b.mkv"), (2, "stack://http://nas/f%c3%bcr/c%20cd1.mkv , http://nas/f%c3%bcr/c%20cd2.mkv"), (3, "played.mkv")],
                   {1: 1, 2: 2})
    files = ["http://nas/f%C3%BCr/" + name for name in ("a%20b.mkv", "c%20cd1.mkv", "c%20cd2.mkv", "played.mkv", "new.mkv")]
    assert kodi.port.not_in_library(files) == files[3:]


def test_titles_to_match_later(kodi):
    db = video_database(kodi, [], {})
    db.execute("INSERT INTO episode VALUES (9, 9, 5)")
    db.executemany("INSERT INTO uniqueid VALUES (?, ?, 'x', ?)", [
        (1, "movie", "lantern.pending"), (2, "movie", "lantern.unmatched"), (3, "movie", "tmdb"), (4, "tvshow", "lantern.pending"),
        (9, "episode", "lantern.pending")])
    db.commit()
    assert kodi.port.waiting_for_match() == {("movie", 1), ("tvshow", 4), ("tvshow", 5)}


def test_what_the_screen_says_about_missing_files(kodi):
    window = kodi.ui.SetupWindow("Lantern")
    report = importlib.import_module("lantern.controller").Report
    item = {"label": "A film"}
    window.show("ready", titles=0, item=item, scanning=True)
    assert "still being added" in window.properties["text"] and not window.properties["browse"]
    for titles, found, said, browse in (
            (3, report(3, 0, "smb://nas/a/"), "Everything is added. Titles: 3", ""),
            (0, report(3, 3, "smb://nas/a/"), "None of the 3 files were recognised", "Browse files"),
            (2, report(3, 1, "smb://nas/a/"), "Titles: 2. 1 of 3 files were not recognised", "Browse files"),
            (2, report(None, 0, "smb://nas/a/"), "Not every folder could be checked", "Browse files")):
        window.progress(titles, False, found)
        assert said in window.properties["text"] and window.properties["browse"] == browse
    window.onClick(kodi.ui.BROWSE)
    assert not window.closed  # the press came too soon after the focus moved
    window._armed_at = 0
    window.onClick(kodi.ui.BROWSE)
    assert window.closed and window.browse == "smb://nas/a/" and not window.chosen


def test_browsing_opens_the_folder(kodi):
    kodi.port.browse('smb://nas/a, "b"/')
    assert kodi.run == ['ActivateWindow(videos,"smb://nas/a, \\"b\\"/",return)']


# The service

PROFILE = {"version": 1, "sources": [{"name": "Films", "url": "dav://nas/films/", "content": "movies"}]}


@pytest.fixture
def service(kodi):
    video_database(kodi, [], {})
    return kodi.service.Service()


def drop(service, name):
    os.makedirs(service.inbox.folder, exist_ok=True)
    path = os.path.join(service.inbox.folder, name)
    with open(path, "w") as out:
        json.dump(PROFILE, out)
    return path


@pytest.mark.parametrize("answer", [False, True])
def test_a_file_from_another_app_needs_a_yes(kodi, service, answer):
    kodi.yes = answer
    path = drop(service, "shared.untrusted.json")
    service.inbox.process()
    assert len(kodi.asked) == 1 and "nas" in kodi.asked[0] and not os.path.exists(path)
    bound = [params for method, params in kodi.calls if method == "VideoLibrary.SetSourceContent"]
    if answer:
        assert kodi.sources == [("video", "Films", "dav://nas/films/", "", "")]
        assert [(b["path"], b["scraperid"], b["refresh"]) for b in bound] == [
            ("dav://nas/films/", "metadata.mine", False), ("dav://nas/films/", "metadata.mine", True)]
        assert service.waiting and service.state.phase == "configured"
    else:
        assert not kodi.sources and not bound and not service.waiting and service.state.phase == "new"
        assert not os.path.exists(kodi.userdata / "sources.xml")


def test_people_who_have_sources_get_no_first_run_screen(kodi, service):
    assert service.first_run
    (kodi.userdata / "sources.xml").write_text("<sources><video><source><name>Mine</name></source></video></sources>")
    assert not kodi.service.Service().first_run


@pytest.mark.parametrize("phase", ["configured", "new"])
def test_first_upgrade_offers_accounts_once_without_resetting_old_setup(kodi, service, monkeypatch, phase):
    from lantern.state import State
    from lantern import streaming
    wizard = []
    monkeypatch.setattr(streaming, "welcome", lambda: wizard.append("welcome"))
    service.state.phase, service.state.dismissed = phase, True
    service.state.save()
    service.dashboard = object()
    service.first_run = not service.state.accounts_seen
    service._looked.set()
    kodi.true.add("Window.IsActive(startup) | Window.IsActive(home)")
    service._next()
    service._next()
    saved = State(service.state.path)
    assert wizard == ["welcome"] and saved.accounts_seen
    assert saved.phase == phase and saved.dismissed

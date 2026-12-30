"""Inbox, provisioning queue and first-run logic, with stand-ins for Kodi and for the window."""
import json
import os
import subprocess
import sys
import threading
import time

import pytest
from conftest import ADDON
from lantern import apply, controller, discovery, inbox, provision, rematch
from lantern.profile import validate
from lantern.state import State
from test_apply import FakePort

URL = "smb://nas/films/"


def data(url=URL, **more):
    return {"version": 1, "sources": [{"name": "Films", "url": url, "content": "movies"}], **more}


def wait_for(check, seconds=5):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.02)
    return False


class Port(FakePort):
    def __init__(self, tree):
        super().__init__(tree)
        self.is_scanning, self.library, self.missing = False, (0, None), []
        self.login = None

    def list_dir(self, url, username="", password=""):
        if self.login and (username, password) != self.login:
            raise apply.ProbeError("login", url)
        return super().list_dir(url, username, password)

    def list_shares(self, url, username="", password=""):
        return [] if self.login and (username, password) != self.login else ["films", "print$"]

    def scan(self, kind):
        self.scans.append(kind)

    def scanning(self, kind=""):
        return self.is_scanning

    def not_in_library(self, files):
        return [f for f in files if f in self.missing]

    def titles(self):
        return self.library


@pytest.fixture
def port():
    return Port({URL: ([], ["A film.mkv"])})


@pytest.fixture
def made(tmp_path, port, monkeypatch):
    monkeypatch.setattr(provision, "QUIET_SECONDS", 0.1)
    monkeypatch.setattr(provision, "START_SECONDS", 0)
    logs = []
    prov = provision.Provisioner(port, State(str(tmp_path / "state.json")), logs.append)
    prov.logs = logs
    return prov


# Inbox

class Box(inbox.Inbox):
    def __init__(self, folder, prov, answers=()):
        self.answers, self.asked, self.problems = list(answers), [], []
        super().__init__(str(folder), prov, self._ask, prov.logs.append, self.problems.append)

    def _ask(self, wanted):
        self.asked.append(wanted.hosts)
        return self.answers.pop(0)

    def put(self, name, value, age=60):
        path = os.path.join(self.folder, name)
        with open(path, "wb") as out:
            out.write(value if isinstance(value, bytes) else json.dumps(value).encode())
        os.utime(path, (time.time() - age,) * 2)

    @property
    def left(self):
        return sorted(os.listdir(self.folder))


def test_inbox_applies_and_deletes(tmp_path, made, port):
    box = Box(tmp_path / "in", made)
    box.put("a.json", data())
    box.put("note.txt", b"x")
    assert box.process() == 1 and box.left == ["note.txt"] and not box.asked
    assert made.state.phase == "configured" and port.scans == [URL]


def test_untrusted_needs_a_yes(tmp_path, made, port):
    box = Box(tmp_path / "in", made, [False, None, True])
    box.put("a.UNTRUSTED.json", data())
    assert box.process() == 0 and box.left == [] and port.writes == 0 and box.asked == [["nas"]]
    box.put("a.untrusted.json", data())
    assert box.process() == 0 and box.left == ["a.untrusted.json"]  # could not ask, so it stays
    assert box.process() == 1 and box.left == []


def test_repeated_refusals_stop_the_questions(tmp_path, made):
    box = Box(tmp_path / "in", made, [False] * 3)
    for i in range(6):
        box.put("%d.untrusted.json" % i, data())
    box.process()
    assert len(box.asked) == 3 and box.left == []


def test_damaged_files(tmp_path, made):
    box = Box(tmp_path / "in", made)
    box.put("half.json", b'{"version": 1, "sour', age=0)
    box.put("bad.json", b"{")
    box.put("big.json", b" " * 70000, age=0)
    secret = tmp_path / "secret"
    secret.write_text(json.dumps(data()))
    os.symlink(secret, tmp_path / "in" / "link.json")
    os.mkfifo(tmp_path / "in" / "pipe.json")
    assert box.process() == 0
    assert box.left == ["half.json"] and secret.exists() and len(box.problems) == 2


@pytest.mark.parametrize("in_place", [False, True])
def test_a_profile_that_replaced_the_confirmed_one_is_kept(tmp_path, made, port, in_place):
    port.tree[URL + "new/"] = ([], [])
    box = Box(tmp_path / "in", made, [True, True])
    newer = data(URL + "new/")

    def replace(wanted, ask=box.confirm):
        if len(box.asked) == 0:
            if not in_place:
                os.unlink(os.path.join(box.folder, "a.untrusted.json"))
            box.put("a.untrusted.json", newer, age=0)
        return ask(wanted)
    box.confirm = replace
    box.put("a.untrusted.json", data())
    assert box.process() == 1 and box.left == ["a.untrusted.json"]
    assert URL + "new/" not in port.content  # only what was confirmed
    assert box.process() == 1 and box.left == [] and len(box.asked) == 2 and URL + "new/" in port.content


def test_unreachable_server_is_retried(tmp_path, made, port, monkeypatch):
    box = Box(tmp_path / "in", made, [True])
    tree, port.tree = port.tree, {}
    box.put("a.untrusted.json", data())
    assert box.process() == 0 and box.left == ["a.untrusted.json"] and len(box.problems) == 1
    port.tree = tree
    assert box.process() == 0  # not yet due
    monkeypatch.setattr(inbox.time, "monotonic", lambda t=time.monotonic: t() + 100)
    assert box.process() == 1 and len(box.asked) == 1  # and the question is not asked twice


# Library scans

@pytest.mark.parametrize("registered", [False, True])
def test_entries_kodi_knows_are_left_to_kodi(made, port, registered):
    """With addSource, putting entries back at shutdown would undo what the user deleted in Kodi."""
    port.register_sources = lambda entries: registered
    made.provision(validate(data()))
    port.files["sources.xml"] = b"<sources/>"
    made.reassert()
    assert (URL.encode() in port.files["sources.xml"]) != registered
    port.live = False
    assert made.provision(validate(data())).needs_restart != registered


def test_new_folders_are_scanned_by_kodis_own_queue(made, port):
    port.tree[URL + "b/"] = ([], [])
    port.tree["smb://nas/songs/"] = ([], [])
    port.is_scanning = True
    made.provision(validate({"version": 1, "sources": [
        {"name": "a", "url": URL, "content": "movies"}, {"name": "b", "url": URL + "b/", "content": "tvshows"},
        {"name": "c", "url": "smb://nas/songs/", "content": "music"}]}))
    made.tick()
    assert port.scans == [URL, URL + "b/"] and made.busy_scanning  # music would stop the scan that runs
    port.is_scanning = False
    made.tick()
    made.tick()
    assert port.scans == [URL, URL + "b/", "music"] and wait_for(lambda: not made.busy_scanning)


def test_a_known_folder_is_scanned_again_unless_that_would_stop_a_scan(made, port):
    made.provision(validate(data()))
    made.provision(validate(data()))
    port.is_scanning = True
    made.provision(validate(data()))
    assert port.scans == [URL, "video"]


def test_no_scan_while_a_restart_is_due(made, port):
    port.live = False
    made.provision(validate(data(autoplay="first")))
    made.tick()
    again = State(made.state.path)
    assert port.scans == [] and again.resume and again.autoplay and again.follow == [URL]


def test_a_scan_that_cannot_start_is_no_failure(made, port, monkeypatch):
    real = port.set_content

    def refuse(url, content, scan=False):
        if scan:
            raise RuntimeError("busy")
        real(url, content)
    monkeypatch.setattr(port, "set_content", refuse)
    assert made.provision(validate(data())).changed and any("could not start a scan" in line for line in made.logs)


# Titles that were added without internet

class Library:
    def __init__(self, waiting, matches=()):
        self.waiting, self.matches, self.answers, self.busy, self.asked, self.probes = set(waiting), set(matches), True, False, [], 0

    def waiting_for_match(self):
        return set(self.waiting)

    def film_database_answers(self):
        self.probes += 1
        return self.answers

    def match_again(self, kind, ident):
        self.asked.append((kind, ident))
        self.waiting -= {(kind, ident)} & self.matches

    def scanning(self):
        return self.busy

    playing = scanning


def test_titles_are_matched_once_the_database_answers():
    films = [("movie", n) for n in range(rematch.BATCH + 5)]
    library = Library(films, films)
    library.answers = False
    job = rematch.Rematcher(library, lambda text: None)
    for now in range(25):
        job.tick(now)
    assert library.probes == 1 and library.asked == []
    library.answers, library.busy = True, True
    job.tick(40)
    assert library.asked == []
    library.busy = False
    job.tick(41)
    assert len(library.asked) == rematch.BATCH
    job.tick(45)
    assert sorted(library.asked) == films and not library.waiting


def test_a_title_that_stays_unmatched_is_not_asked_for_again():
    library = Library([("movie", 1), ("tvshow", 1)], [("tvshow", 1)])
    job = rematch.Rematcher(library, lambda text: None)
    for now in range(0, 4000, 2):
        job.tick(now)
    assert library.asked == [("movie", 1), ("tvshow", 1)]


# First-run logic

class View:
    def __init__(self, login=None):
        self.modes, self.problems, self.login, self.item, self.played = [], [], login, None, None
        self.said = []

    def show(self, mode, item=None, report=None, scanning=False, **values):
        self.item = item or self.item
        if mode == "ready":
            self.said.append((scanning, report))
        self.modes.append(mode)

    def ask_login(self, name, url, username):
        return self.login

    def choose(self, name, options):
        return options[0]

    def problem(self, kind):
        self.problems.append(kind)

    def play(self, item):
        self.played = item

    def progress(self, titles, scanning, report=None):
        self.said.append((scanning, report))

    def ignore(self, *a):
        pass

    pairing = searching = found = pairing_locked = ignore


@pytest.fixture
def make(made, port):
    made_ones = []

    def build(**kw):
        view = View(**kw)
        ctl = controller.Controller(view, port, made, made.logs.append, address=lambda: "127.0.0.1")
        made.on_applied = ctl.applied
        made_ones.append(ctl)
        return ctl, view
    yield build
    for ctl in made_ones:
        ctl.close()


def item(url=URL, login=False):
    return discovery.Found("Films", "nas", url, login, None)


def test_one_press_leads_to_something_to_play(make):
    ctl, view = make()
    ctl.accept(item())
    assert wait_for(lambda: "ready" in view.modes)
    assert view.item == {"label": "A film", "file": URL + "A film.mkv", "item": {"file": URL + "A film.mkv"}}


def test_files_that_are_not_in_the_library_are_reported(make, port):
    port.tree[URL] = (["Extras", "b"], ["A film.mkv", "A film.nfo", "x-trailer.mkv"])
    port.tree[URL + "b/"] = ([], ["home.mkv"])
    port.missing = [URL + "b/home.mkv"]
    ctl, view = make()
    ctl.accept(item())
    assert wait_for(lambda: view.said and view.said[-1][1], 8)
    assert view.said[-1] == (False, controller.Report(2, 1, URL))
    assert port.scans == [URL, "video"]  # one more look before saying so
    assert all(scanning for scanning, report in view.said if report is None)


def test_a_second_scan_can_find_the_rest(make, port, monkeypatch):
    port.missing = [URL + "A film.mkv"]
    monkeypatch.setattr(port, "scan", lambda kind: port.missing.clear())
    ctl, view = make()
    ctl.accept(item())
    assert wait_for(lambda: view.said and view.said[-1][1], 8) and view.said[-1][1].missing == 0


def test_an_unreadable_folder_is_not_passed_off_as_complete(make, port):
    port.tree[URL] = (["gone"], ["A film.mkv"])
    ctl, view = make()
    ctl.accept(item())
    assert wait_for(lambda: view.said and view.said[-1][1]) and view.said[-1][1].files is None


def test_library_title_wins_and_autoplay(make, made, port):
    port.library = (3, {"label": "A Film", "file": "x", "item": {"movieid": 1}})
    _, view = make()
    made.provision(validate(data(autoplay="first")))
    assert wait_for(lambda: view.played) and view.played["item"] == {"movieid": 1}


def test_share_that_asks_for_a_login(make, port):
    port.login = ("me", "pw")
    ctl, view = make(login=("me", "pw"))
    ctl.accept(item())
    assert wait_for(lambda: "progress" in view.modes) and view.problems == ["login"]


def test_server_that_hides_its_shares(make, port):
    port.login = ("me", "pw")
    ctl, view = make(login=("me", "pw"))
    ctl.accept(item("smb://nas/", True))
    assert wait_for(lambda: "progress" in view.modes)
    assert [s.url for s in ctl.provisioner._plans[0].profile.sources] == [URL]


def test_wrong_login_and_cancel(make, port):
    port.login = ("me", "pw")
    ctl, view = make(login=("me", "bad"))
    ctl.accept(item())
    assert wait_for(lambda: len(view.problems) == 4) and port.writes == 0
    ctl, view = make(login=None)
    ctl.accept(item())
    assert wait_for(lambda: view.problems == ["login"]) and view.modes[-1] == "setup"


def test_restart_is_announced(make, port):
    port.live = False
    ctl, view = make()
    ctl.accept(item())
    assert wait_for(lambda: view.modes[-1:] == ["restart"])


def test_phone_callbacks(make, port):
    ctl, _ = make()
    ctl.items = [item(), item("smb://nas/", True)]
    assert [f["login"] for f in ctl.found()] == [False, True]
    assert ctl.test({"url": "smb://nas/", "bare": True, "username": "", "password": ""})["choose"]
    assert ctl.test({"url": URL, "bare": False, "username": "", "password": ""}) == {"ok": True, "folders": []}
    assert ctl.test({"url": "smb://nas/no/", "bare": False, "username": "", "password": ""})["problem"] == "unreachable"
    assert ctl.apply(validate(data("smb://nas/no/"))) == {"ok": False, "problem": "unreachable", "failed": ["Films"]}
    port.fail_on = "sources.xml"
    assert ctl.apply(validate(data())) == {"ok": False, "problem": "write", "failed": []}
    assert ctl.apply(validate(data())) == {"ok": True}


def test_typed_addresses():
    p = controller.parse_address
    assert p("nas/films") == p("\\\\NAS\\films") == p("//nas/films/") == URL
    assert p("nas") == p("smb://nas/") == "smb://nas/"
    assert p("https://h/a b") == "https://h/a%20b/"
    assert p("") is p("u@nas") is p("ftp://x/y") is p("smb://u:p@nas/x") is None


def test_closing_leaves_no_threads(make):
    before = set(threading.enumerate())
    ctl, _ = make()
    ctl.view.pairing = lambda server: None
    ctl._begin_search = lambda: None
    ctl.open()
    assert wait_for(lambda: ctl._pairing)
    ctl.close()
    assert wait_for(lambda: not [t for t in set(threading.enumerate()) - before if t.is_alive()], 1.5)


def test_pictures_match_their_source(tmp_path):
    (tmp_path / "resources/skins/default/media").mkdir(parents=True)
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "make_art.py")
    subprocess.run([sys.executable, script, str(tmp_path)], check=True)
    image = pytest.importorskip("PIL.Image", exc_type=ImportError)
    name = "resources/skins/default/media/lantern-white.png"
    assert image.open(tmp_path / name).tobytes() == image.open(ADDON / name).tobytes()


def test_every_string_exists():
    import re
    po = (ADDON / "resources/language/resource.language.en_gb/strings.po").read_text()
    known = set(re.findall(r'msgctxt "#(\d+)"', po))
    files = [*ADDON.rglob("*.py"), *ADDON.rglob("*.xml")]
    used = {n for f in files for n in re.findall(r"\b30\d{3}\b", f.read_text())}
    assert used <= known, used - known

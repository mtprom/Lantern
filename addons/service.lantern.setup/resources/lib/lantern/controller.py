"""What the first-run screen does, without any Kodi window code.

The view is told what to show through show(mode, **values), found(list) and note(text). Modes: setup, busy, progress,
ready, restart, empty, live. Calls come from worker threads.
"""
import re
import threading
from collections import namedtuple

from . import apply, discovery, media, netcheck, profile
from .discovery import nfs
from .pairing.server import PairingServer, local_address

# How the files in the added folders compare with the library. files is None if not every folder could be looked at.
Report = namedtuple("Report", "files missing url")


def parse_address(text):
    """Turn what someone types with a remote into a URL. No scheme means SMB. Returns None if it cannot be one."""
    text = text.strip().replace("\\", "/")
    if "://" not in text:
        text = "smb://" + text.lstrip("/")
    if re.match(r"(?i)smb://[^/@;]+/?\Z", text):
        checked = parse_address(text.rstrip("/") + "/x")
        return checked and checked[:-2]
    try:
        return profile.normalise_url(text)
    except profile.ProfileError:
        return None


class Controller:
    def __init__(self, view, port, provisioner, log, name="Lantern", address=local_address):
        self.view, self.port, self.provisioner, self.log, self.name = view, port, provisioner, log, name
        self._address = address
        self.items = []
        self._pairing = self._search = self._last_pairing = None
        self._lock = threading.Lock()
        self._closed = threading.Event()
        self._busy = threading.Event()
        self._following = False

    # Life cycle

    def open(self):
        self._start(self._open)

    def _open(self):
        self._begin_pairing()
        self._begin_search()

    def _start(self, target, *args):
        threading.Thread(target=target, args=args, daemon=True, name="lantern-" + target.__name__).start()

    def close(self):
        """The screen has closed. A phone whose profile was accepted can still fetch the answer for a moment."""
        self._closed.set()
        with self._lock:
            pairing, self._pairing = self._pairing, None
            search, self._search = self._search, None
        if pairing:
            pairing.finish()
        if search:
            search.cancel()

    def shutdown(self):
        """Kodi is closing, and waits for every thread."""
        self.close()
        if self._last_pairing:
            self._last_pairing.stop()

    def pairing_open(self):
        return self._last_pairing is not None and self._last_pairing.is_open

    # Phone

    def _begin_pairing(self):
        address = None
        while address is None:  # Wi-Fi may still be connecting
            address = self._address()
            if address is None:
                self.view.pairing(None)
                if self._closed.wait(2.0):
                    return
        try:
            server = PairingServer(address, self, self._pairing_ended, self.name)
        except OSError as err:
            self.log("the pairing page could not start: %s" % err)
            self.view.pairing(None)
            return
        with self._lock:
            if self._closed.is_set():
                server.stop()
                return
            self._pairing = self._last_pairing = server
        server.start()
        self.view.pairing(server)

    def _pairing_ended(self, reason):
        with self._lock:
            self._pairing = None
        if reason == "success" or self._closed.is_set() or self._following:
            return
        self.log("pairing ended: " + reason)
        if reason == "locked":
            self.view.pairing_locked()
        else:
            self._begin_pairing()

    def renew_pairing(self):
        self._start(self._begin_pairing)

    # Callbacks of the pairing server

    def found(self):
        return [{"label": "%s (%s)" % (f.name, f.server) if f.name != f.server else f.server, "url": f.url, "login": f.login}
                for f in self.items]

    def test(self, request):
        url, login = request["url"], (request["username"], request["password"])
        if request["bare"]:
            if url.startswith("smb:"):
                folders = self.port.list_shares(url, *login)
                problem = None if folders else "login"
            else:
                folders = [f.lstrip("/") for f in nfs.exports(profile.split_url(url).host)]
                problem = None if folders else "other"
            if problem:
                problem = problem if netcheck.reachable(url) else "unreachable"
            return {"ok": not problem, "problem": problem, "folders": folders[:60], "choose": True}
        try:
            folders, _ = self.port.list_dir(url, *login)
        except apply.ProbeError as err:
            return {"ok": False, "problem": err.kind}
        return {"ok": True, "folders": sorted(folders, key=str.lower)[:60]}

    def apply(self, wanted):
        problem = self._provision(wanted)
        if problem is None:
            return {"ok": True}
        return {"ok": False, "problem": problem[0], "failed": problem[1]}

    # Applying

    def _provision(self, wanted):
        """None, or (problem kind, names of the sources that failed)."""
        self._busy.set()
        self.view.show("busy")
        try:
            self.provisioner.provision(wanted)  # on success on_applied leads to applied()
            return None
        except apply.ApplyError as err:
            self.log("not applied: %s" % err)
            self.view.show("setup")
            if err.problems:
                return err.problems[0][1], [name for name, _ in err.problems]
            return "write", []
        finally:
            self._busy.clear()

    # On the TV

    def _begin_search(self):
        while not self._closed.is_set() and not self._following:
            address = self._address()
            if address is None:
                if self._closed.wait(2.0):
                    return
                continue
            search = discovery.Discovery(address, self.port.list_shares, self._found, self._closed.is_set)
            with self._lock:
                if self._closed.is_set():
                    return
                self._search = search
            self.view.searching(True)
            search.run()
            self.view.searching(False)
            if self.items or self._closed.wait(20.0):  # someone may be switching the server on right now
                return

    def _found(self, item):
        with self._lock:
            self.items = sorted(self.items + [item], key=discovery.rank)
            items = list(self.items)
        self.view.found(items)

    def accept(self, item):
        """One press on a found folder."""
        self._start(self._accept_found, item)

    def _accept_found(self, item):
        if not self._busy.is_set() and not self._following:
            self.view.show("busy")
            url = discovery.stable_url(item)
            if item.login:
                self.view.show("setup")
            self._accept(item.name, url, item.login)

    def enter(self, text):
        """An address typed with the remote."""
        url = parse_address(text)
        if url is None:
            self.view.problem("address")
            return
        name = media.title_of(url) if url.count("/") > 3 else profile.split_url(url + "x").host
        self._start(self._accept, name, url, False)

    def _accept(self, name, url, needs_login):
        if self._busy.is_set() or self._following:
            return
        username = password = ""
        for _ in range(4):
            if needs_login:
                login = self.view.ask_login(name, url, username)
                if login is None:
                    return
                username, password = login
            if url.startswith("smb:") and url.count("/") == 3:  # a server, not yet a folder
                shares = [s for s in self.port.list_shares(url, username, password) if not discovery.IGNORED.search(s)]
                if not shares:
                    needs_login = True
                    if username:
                        self.view.problem("login")
                    continue
                share = shares[0] if len(shares) == 1 else self.view.choose(name, shares)
                if share is None:
                    return
                name, url = share, profile.normalise_url(url + share)
            try:
                wanted = profile.validate({"version": 1, "sources": [
                    {"name": name[:profile.MAX_NAME], "url": url, "content": media.by_name(name) or "mixed",
                     "username": username, "password": password}]})
            except profile.ProfileError as err:
                self.log("cannot use this folder: %s" % err)
                self.view.problem("other")
                return
            problem = self._provision(wanted)
            if problem is None:
                return
            self.view.problem(problem[0])
            if problem[0] != "login":
                return
            needs_login = True

    # After something was applied, from here or from the inbox

    def applied(self, wanted, result):
        if self._closed.is_set():
            return
        self._following = True
        with self._lock:
            search, self._search = self._search, None
        if search:
            search.cancel()  # the pairing server stops by itself once the phone has its answer
        if result.needs_restart:
            self.view.show("restart")
            return
        if wanted.live_tv and not wanted.sources:  # there are no folders to follow
            self.view.show("live")
            return
        self.view.show("progress", titles=0)
        self._start(self._follow, wanted, (), wanted.autoplay == "first")

    def resume(self, urls, autoplay=False):
        """After a restart: no profile at hand, but the logins are in place now."""
        self._following = True
        self.view.show("progress", titles=0)
        self._start(self._follow, None, urls, autoplay)

    def _follow(self, wanted, urls, autoplay):
        """Watch the library fill up and offer the first thing to play."""
        sources = {u: ("", "") for u in urls}
        if wanted:
            sources = {s.url: (s.username, s.password) for s in wanted.sources if s.content != "music"}

        def lister(url):
            login = next((v for k, v in sources.items() if url.startswith(k)), ("", ""))
            return self.port.list_dir(url, *login)
        ready, counted = [], []

        def look():
            file = media.first_video(lister, list(sources), stop=self._closed.is_set)
            if file:
                label = media.title_of(file).rsplit(".", 1)[0]
                ready.append({"label": label, "file": file, "item": {"file": file}})
            counted.append(media.videos(lister, list(sources), stop=self._closed.is_set))
        self._start(look)
        shown, idle, report, tried = False, 0, None, False
        while not self._closed.wait(1.0):
            try:
                titles, first = self.port.titles()
                scanning = self.provisioner.busy_scanning
                if not scanning and counted and not report:
                    report = self._compare(sources, *counted[0])
                    if report.missing and not tried:
                        # Kodi can lose a scraper's answer (docs/research/metadata.md). It looks again at folders where that happened.
                        self.provisioner.scan_again()
                        report, tried = None, True
            except Exception as err:
                self.log("library: %s" % type(err).__name__)
                titles, first, scanning = 0, None, self.provisioner.busy_scanning
            working = scanning or report is None  # never say that all is done before it has been checked
            item = first or (ready[0] if ready else None)
            if item and not shown:
                shown = True
                if autoplay:
                    self.view.play(item)
                    return
                self.view.show("ready", item=item, titles=titles, scanning=working, report=report)
            else:
                self.view.progress(titles, working, report)
            idle = 0 if working else idle + 1
            if idle > 15:
                if not shown:
                    self.view.show("empty", report=report)
                return

    def _compare(self, sources, files, complete):
        missing = self.port.not_in_library(files)
        if missing:
            self.log("%d of %d files are not in the library" % (len(missing), len(files)))
        where = missing[0] if missing else ""
        url = next((u for u in sources if where.startswith(u)), next(iter(sources), ""))
        return Report(len(files) if complete else None, len(missing), url)

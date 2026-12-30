"""Keeps the home screen's Continue Watching row and the choice between copies of a title up to date."""
import json
import os
import sqlite3
import threading
import time

import xbmc
import xbmcgui
import xbmcvfs

from . import netcheck, probe, versions, watching
from .kodiport import log, rpc
from .state import write_atomic
from .ui import text

HOME = 10000
SETTLE_SECONDS = 1         # Kodi stores the position shortly after a video stops
SETTLE_LIMIT = 5           # and a scan sends notices without a pause
REST = 5                   # after a look at the library, as many times as long as it took
REST_SCANNING = 10
RETRY_SECONDS = 30
SERIES = 40                # looked through for cards
KEEP_SECONDS = 30 * 86400  # look inside a file again after this
LOOK_SECONDS = 2           # for looking at files, in one tick
AGAIN_SECONDS = 600        # a server or file that did not answer. Doubles every time, up to a day
SAVE_SECONDS = 60
NOTICES = ("Player.OnStop", "VideoLibrary.OnUpdate", "VideoLibrary.OnRemove", "VideoLibrary.OnCleanFinished",
           "VideoLibrary.OnScanFinished")
EPISODE = ["title", "showtitle", "season", "episode", "file", "playcount", "lastplayed", "resume", "runtime"]
SERVERS = ("smb", "nfs", "http", "https", "dav", "davs")


class Home:
    def __init__(self, port, folder):
        self.port = port
        self._file = os.path.join(folder, "copies.json")
        # copies: {path: [time, width, height, languages, sidecars]}, chosen: {file: {files, copy, event, by_hand}}.
        # The number of a film changes when Kodi refreshes it, so the first of its files stands for it.
        self._known = self._load()
        self._saved, self._changed = time.monotonic(), False
        self._lock = threading.Lock()   # notice() comes from another thread
        self._due, self._since, self._rest_until = 0.0, None, 0.0
        self._choose_at = 0.0           # None: nothing to do until the next scan
        self._scans = self._scans_seen = 0
        self._key_of = {}               # {file: its key in chosen}
        self._shown, self._row = {}, []  # what the skin has: its settings, and the cards
        self._show_lock = threading.Lock()
        self._failed = {}               # {server or path: (not before, seconds to wait the next time)}
        self._answered = {}             # {server: when}
        self._folders = {}              # {folder: (when, files)}

    def notice(self, method):
        """Called from Kodi's notifications."""
        if method not in NOTICES:
            return
        now = time.monotonic()
        with self._lock:
            if method == "Player.OnStop":
                self._rest_until = 0.0
            if method == "VideoLibrary.OnScanFinished":
                self._scans += 1
            self._since = self._since or now
            self._due = max(min(now + SETTLE_SECONDS, self._since + SETTLE_LIMIT), self._rest_until)

    def tick(self):
        """Call about once a second."""
        with self._lock:
            now = time.monotonic()
            due = self._due is not None and now >= self._due
            if due:
                self._due = self._since = None
        if due:
            self._refresh()
        if self._scans != self._scans_seen:
            self._scans_seen = self._scans
            self._choose_at = 0.0
            self._failed.clear()  # what did not answer before may be there again
        if self._choose_at is not None and time.monotonic() >= self._choose_at and not self._busy():
            self._choose_films()

    def _busy(self):
        return self.port.scanning("video") or xbmc.getCondVisibility("Player.HasVideo")

    def _refresh(self):
        began = time.monotonic()
        try:
            self._follow_viewer()
            self._publish(self._cards())
        except Exception:  # the library is locked or a title has just gone: again later, service.py logs it
            with self._lock:
                self._due = self._due or time.monotonic() + RETRY_SECONDS
            raise
        now = time.monotonic()
        with self._lock:
            self._rest_until = now + max(REST * (now - began), REST_SCANNING if self.port.scanning("video") else 0)
            if self._due is not None:
                self._due = max(self._due, self._rest_until)

    # The row

    def _cards(self):
        words = {"left": text(30105), "next": text(30106), "movie": text(30107), "series": text(30108)}
        unfinished = {"field": "inprogress", "operator": "true", "value": ""}
        recent = {"method": "lastplayed", "order": "descending"}
        films = rpc("VideoLibrary.GetMovies", filter=unfinished, sort=recent, limits={"start": 0, "end": watching.LIMIT + len(self._known["removed"])},
                    properties=["title", "year", "file", "lastplayed", "resume", "art"]).get("movies", [])
        shows = rpc("VideoLibrary.GetTVShows", properties=["title", "year", "uniqueid", "lastplayed", "watchedepisodes", "episode"])
        rows = ([row for ident in idents for row in
                 rpc("VideoLibrary.GetEpisodes", tvshowid=ident, properties=EPISODE).get("episodes", [])]
                for idents in watching.groups(shows.get("tvshows", []))[:SERIES])
        return [self._with_picture(card) for card in watching.cards(films, rows, words, lambda copy: self.inspect(copy.path)[0],
                                                                         self._known["removed"])]

    @staticmethod
    def _with_picture(card):
        kind, ident = card.key
        if kind != "episode":
            return card
        art = rpc("VideoLibrary.GetEpisodeDetails", episodeid=ident, properties=["art"])["episodedetails"].get("art") or {}
        return card._replace(art=watching.picture(art, "tvshow.fanart", "fanart", "thumb", "tvshow.poster"))

    def _publish(self, found):
        with self._show_lock:  # remove() may come in between
            self._row = [card for card in found if not watching.is_removed(card, self._known["removed"])]
            self._show(watching.strings(self._row))

    def remove(self, path):
        """Take a title off the row. Its file, its position and its watched mark stay; playing it again brings it back."""
        card = next((c for c in self._row if c.path == path), None)
        if card is None:
            return None
        with self._show_lock:
            self._known["removed"] = dict(self._known["removed"], **{watching.name_of(card): card.date})
        self._publish(self._row)
        self._changed = True
        with self._lock:
            self._due = 0.0  # for a title that did not fit before, and to save this
        return card.title

    @staticmethod
    def steady():
        """Rows come and go while the home screen is open. Keep a row that exists selected (Home.xml shows its title at the
        top) and the focus on something. Called a few times a second, so it does nothing in most calls."""
        has = xbmc.getCondVisibility
        if not has("Window.IsActive(home) + !System.HasModalDialog"):
            return
        rows = [("50", "!String.IsEmpty(Skin.String(cw.1.path))"), ("51", "Library.HasContent(movies)"),
                ("52", "Library.HasContent(tvshows)")]
        there = [row for row, condition in rows if has(condition)]
        window = xbmcgui.Window(HOME)
        selected = window.getProperty("row")
        # Continue Watching has just appeared or gone: go to it, unless someone is in another row
        first = there[0] if there else ""
        if selected not in there or first != window.getProperty("first") and not has("Control.HasFocus(51) | Control.HasFocus(52)"):
            window.setProperty("row", first)
        elif first != window.getProperty("first"):  # a row came or went above the one someone is in: scroll back to that
            xbmc.executebuiltin("SetFocus(%s)" % ("51" if has("Control.HasFocus(51)") else "52"))
        window.setProperty("first", first)
        focus = xbmc.getInfoLabel("System.CurrentControlID")
        if focus in ("", "0") or focus in ("50", "12") and "50" not in there:  # Kodi leaves the focus on a row that has gone
            xbmc.executebuiltin("SetFocus(%d)" % (11 if there else 15))

    def _show(self, wanted):
        for name, value in wanted.items():
            if name not in self._shown:
                self._shown[name] = xbmc.getInfoLabel("Skin.String(%s)" % name)
            if self._shown[name] != value:
                self._shown[name] = value
                if value:
                    plain = " ".join(value.split("\n")).replace("\\", "\\\\").replace('"', '\\"')
                    xbmc.executebuiltin('Skin.SetString(%s,"%s")' % (name, plain))
                else:
                    xbmc.executebuiltin("Skin.Reset(%s)" % name)

    # Copies of a film. Kodi keeps them as versions of one title and plays the default one.

    def _follow_viewer(self):
        """The copy played last is the default, so that resuming opens it and the watched mark stays. Looks at no files."""
        for film, copies in (self._film_copies() or {}).items():
            self._settle(film, copies)
        self._save()

    def _film_copies(self):
        """{film: copies} or None. Also sorts what is remembered by file."""
        try:
            films = self.port.film_copies()
            self._key_of = {file: key for key, entry in self._known["chosen"].items() for file in entry["files"]}
            return films
        except (RuntimeError, sqlite3.Error) as err:  # the library is in MySQL, or locked
            log("copies of films: %s" % err, xbmc.LOGWARNING)
            return None

    def _choose_films(self):
        """Make the preferred copy of every film its default. Goes on in the next tick if it takes long."""
        self._choose_at = time.monotonic() + AGAIN_SECONDS  # if this fails
        until, again, films = time.monotonic() + LOOK_SECONDS, None, self._film_copies()
        if films is None:
            return
        for film, copies in films.items():
            if self._settle(film, copies):
                continue
            seen = []
            for copy in copies:
                if not self._is_known(copy.path) and (time.monotonic() > until or self._busy()):
                    self._choose_at = 0.0
                    self._save(SAVE_SECONDS)
                    return
                found, complete = self.inspect(copy.path, copy.details)
                if not complete:
                    again = min(again or self._again(copy.path), self._again(copy.path))
                    break  # better the old default than one chosen without knowing
                seen.append(found)
            else:
                current = next((c.path for c in copies if c.default), None)
                self._make_default(film, copies, versions.best(seen, current).path, "", False)
        self._choose_at = again
        there = {c.path for copies in films.values() for c in copies}
        chosen = self._known["chosen"]
        for gone in [k for k, entry in chosen.items() if there.isdisjoint(entry["files"])]:
            del chosen[gone]
            self._changed = True
        self._save()

    def _settle(self, film, copies):
        """Whether the viewer has decided: by playing a copy, or by making one the default by hand."""
        files = sorted(c.path for c in copies)
        current = next((c.path for c in copies if c.default), None)
        old = self._known["chosen"].get(next((self._key_of[f] for f in files if f in self._key_of), None))
        by_hand = bool(old) and old["copy"] in files and current in old["files"] and current != old["copy"]
        kept = current if by_hand else old["copy"] if old else None
        by_hand = by_hand or bool(old) and old["by_hand"] and kept in files
        last = max((c for c in copies if c.started), key=lambda c: c.played, default=None)
        event = "%s %s" % (last.played, last.path) if last else ""
        if last and not (kept in files and old["event"] == event):  # played since, or for the first time
            self._make_default(film, copies, last.path, event, False)
        elif last or by_hand:
            self._make_default(film, copies, kept, event, by_hand)
        return bool(last or by_hand)

    def _make_default(self, film, copies, path, event, by_hand):
        wanted = next(c for c in copies if c.path == path)
        if not wanted.default:
            choose = getattr(xbmc, "setDefaultVideoVersion", None)  # our patch 0203
            if choose is None or not choose(film, wanted.ident):
                return  # nothing is noted, so the next pass tries again
        chosen, files = self._known["chosen"], sorted(c.path for c in copies)
        entry = {"files": files, "copy": path, "event": event, "by_hand": by_hand}
        if chosen.get(files[0]) != entry:
            for key in {self._key_of[f] for f in files if f in self._key_of}:
                if chosen.pop(key)["copy"] != path:  # if Kodi were killed before this is saved, it would look like a choice by hand
                    self._saved = -float("inf")
            chosen[files[0]] = entry
            self._key_of.update(dict.fromkeys(files, files[0]))
            self._changed = True

    # Looking at one file

    def _is_known(self, path):
        """Whether inspect() answers without looking at the file."""
        seen = self._known["copies"].get(path)
        return bool(seen) and 0 <= time.time() - seen[0] < KEEP_SECONDS or self._again(path) > time.monotonic()

    def _again(self, path):
        """When a file may be looked at again after a failure."""
        return max(self._failed.get(key, (0.0, 0))[0] for key in (path, _server(path)))

    def _fail(self, key):
        wait = self._failed.get(key, (0.0, AGAIN_SECONDS))[1]
        self._failed[key] = time.monotonic() + wait, min(2 * wait, 86400)

    def inspect(self, path, details=None):
        """(versions.Copy, whether the file was looked at). An answer is kept, a failure is not."""
        known = self._known["copies"]
        seen = known.get(path)
        complete = bool(seen)
        if not self._is_known(path):
            try:
                seen = known[path] = [time.time(), *self._look(path)]
                complete = self._changed = True
                self._failed.pop(path, None)
            except (OSError, RuntimeError, ValueError) as err:
                self._fail(path)
                log("looking at a copy: %s" % type(err).__name__, xbmc.LOGWARNING)
        _, width, height, languages, sidecars = seen or (0, 0, 0, None, [])
        if not width or languages is None:  # Kodi may have learned it since
            if details is None:
                try:
                    details = self.port.stream_details(path)
                except (RuntimeError, sqlite3.Error):
                    details = 0, 0, None
            width, height = (width, height) if width else details[:2]
            languages = details[2] if languages is None else languages
        return versions.Copy(path, width, height, languages, sidecars), complete

    def _look(self, path):
        """[width, height, languages, sidecars]. Raises OSError if the server or the file does not answer."""
        place = versions.container(path)
        scheme = place.partition("://")[0] if "://" in place else ""
        if scheme and scheme not in SERVERS:
            return [0, 0, None, []]  # no plain file
        if scheme and not self._answers(place):
            raise ConnectionError(scheme)
        folder = place.rpartition("/")[0] + "/"
        sidecars = versions.own_subtitles(place, self._names(folder))
        found = self._look_inside(place) if place.lower().endswith((".mkv", ".webm")) else None
        return [*(found or (0, 0, None)), sidecars]

    def _answers(self, place):
        server = _server(place)
        if time.monotonic() - self._answered.get(server, -SAVE_SECONDS) < SAVE_SECONDS:
            return True
        if not netcheck.reachable(place):
            self._fail(server)
            return False
        self._failed.pop(server, None)
        self._answered[server] = time.monotonic()
        return True

    def _names(self, folder):
        """versions.names of a folder. The films of a library often are all in one or two."""
        when, names = self._folders.get(folder, (0.0, None))
        if names is None or time.monotonic() - when > SAVE_SECONDS:
            dirs, files = xbmcvfs.listdir(folder)
            if not (dirs or files):  # there is at least the film, so this is a failure
                raise OSError("no listing")
            names = versions.names([folder + f.rpartition("/")[2] for f in files])
            self._folders = dict([*self._folders.items()][-7:])
            self._folders[folder] = time.monotonic(), names
        return names

    @staticmethod
    def _look_inside(path):
        source = xbmcvfs.File(path)
        try:
            total = source.size()

            def read(offset, size):
                if offset >= total > 0:
                    return b""
                source.seek(offset, 0)
                data = bytes(source.readBytes(size))
                if not data or len(data) < min(size, total - offset):
                    raise OSError("cut short")
                return data
            return probe.matroska(read)
        finally:
            source.close()

    def _load(self):
        try:
            with open(self._file, encoding="utf-8") as source:
                known = json.load(source)
            known.setdefault("removed", {})
            if (isinstance(known["removed"], dict) and all(len(v) == 5 for v in known["copies"].values())
                    and all({"files", "copy", "event", "by_hand"} <= set(v) for v in known["chosen"].values())):
                return known
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass
        return {"copies": {}, "chosen": {}, "removed": {}}

    def _save(self, pause=0):
        if not self._changed or time.monotonic() - self._saved < pause:
            return
        limit = time.time() - 2 * KEEP_SECONDS  # an old answer still serves while a server is off
        self._known["copies"] = {k: v for k, v in self._known["copies"].items() if v[0] > limit}
        write_atomic(self._file, json.dumps(self._known).encode())
        self._saved, self._changed = time.monotonic(), False


def _server(path):
    place = versions.container(path)
    return "/".join(place.split("/", 3)[:3]) if "://" in place else ""

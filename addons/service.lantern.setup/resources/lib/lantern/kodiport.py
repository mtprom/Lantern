"""The only module that talks to Kodi for provisioning: file layer, JSON-RPC, settings, library. Needs Kodi 22."""
import glob
import json
import os
import re
import sqlite3
from collections import namedtuple
from urllib.parse import quote

import xbmc
import xbmcgui
import xbmcvfs

from . import media, netcheck
from .apply import ProbeError
from .profile import split_url
from .state import write_atomic
from .xmlstore import with_login

ADDON_ID = "service.lantern.setup"
SCRAPERS = {  # content: (setting that holds the default, fallback)
    "movies": ("scrapers.moviesdefault", "metadata.local"),
    "tvshows": ("scrapers.tvshowsdefault", "metadata.local"),
    "musicvideos": ("scrapers.musicvideosdefault", "metadata.local"),
}
TMDB = "https://api.themoviedb.org/"
PENDING = "lantern.pending"  # id type of our scrapers, see addons/scrapers/README.md


class RpcError(Exception):
    def __init__(self, method, error):
        super().__init__("%s: %s" % (method, error.get("message", "error")))
        self.code = error.get("code")


def log(text, level=xbmc.LOGINFO):
    xbmc.log("[%s] %s" % (ADDON_ID, text), level)


def rpc(method, **params):
    request = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    reply = json.loads(xbmc.executeJSONRPC(json.dumps(request)))
    if "error" in reply:
        raise RpcError(method, reply["error"])
    return reply.get("result")


# started: stopped half way or watched. details: see _details
FilmCopy = namedtuple("FilmCopy", "path ident default started played details")


def _details(rows):
    """(width, height, subtitle languages) from rows of streamdetails. None for the languages if Kodi has not looked."""
    width, height = next(((w or 0, h or 0) for kind, w, h, _ in rows or () if kind == 0), (0, 0))
    return width, height, [lang or "" for kind, _, _, lang in rows if kind == 2] if width else None


class KodiPort:
    def __init__(self):
        self.userdata = xbmcvfs.translatePath("special://profile/")
        self.database = xbmcvfs.translatePath("special://database/")

    # Folders

    def list_dir(self, url, username="", password=""):
        full = with_login(url, username, password)
        if url.startswith(("smb:", "nfs:")) and not netcheck.reachable(url):
            raise ProbeError("unreachable", url)
        dirs, files = xbmcvfs.listdir(full)
        if dirs or files:
            return dirs, files
        # An empty answer is either an empty folder or a failure.
        if not url.startswith(("smb:", "nfs:")):
            kind = netcheck.explain(url, username, password)
            if kind is None:
                return dirs, files
            raise ProbeError(kind, url)
        if xbmcvfs.exists(full):
            return dirs, files
        kind = "other"
        parts = split_url(url)
        if parts.scheme == "smb":
            shares = self.list_shares(url, username, password)
            share = parts.path.split("/")[1].lower()
            if not shares:
                kind = "login"
            elif share not in [s.lower() for s in shares]:
                kind = "notfound"
            elif parts.path.count("/") > 2:
                # Told apart by whether the share itself opens.
                top = url[:len(url) - len(parts.path)] + "/" + parts.path.split("/")[1] + "/"
                opened = any(xbmcvfs.listdir(with_login(top, username, password)))
                kind = "notfound" if opened else "login"
            else:
                kind = "login"
        raise ProbeError(kind, url)

    def list_shares(self, url, username="", password=""):
        """Shared folders of an SMB server, or an empty list if it wants a login."""
        root = re.match(r"smb://[^/]+", url).group(0) + "/"
        return list(xbmcvfs.listdir(with_login(root, username, password))[0])

    # Files in the profile folder

    def read_userdata(self, name):
        try:
            with open(os.path.join(self.userdata, name), "rb") as source:
                return source.read()
        except FileNotFoundError:
            return None

    def write_userdata(self, name, data):
        path = os.path.join(self.userdata, name)
        if data is None:
            if os.path.exists(path):
                os.unlink(path)
        else:
            write_atomic(path, data)

    # Content of a folder

    def _query(self, sql, *values):
        """Read Kodi's video database, for what JSON-RPC does not tell. The newest schema is the running Kodi's; upgrades leave old files."""
        def version(path):
            match = re.search(r"MyVideos(\d+)\.db\Z", path)
            return int(match.group(1)) if match else -1
        files = [f for f in glob.glob(os.path.join(glob.escape(self.database), "MyVideos*.db")) if version(f) > 0]
        if not files:
            raise RuntimeError("no video database")
        path = max(files, key=version).replace("%", "%25").replace("?", "%3f").replace("#", "%23")
        for left in reversed(range(10)):
            db = sqlite3.connect("file:%s?mode=ro" % path, uri=True, timeout=10)
            try:
                return db.execute(sql, values).fetchall()
            except sqlite3.OperationalError as err:  # seen while a scan was writing; the timeout does not cover every case
                log("reading the library: %s" % err, xbmc.LOGWARNING)
                if not left:
                    raise
            finally:
                db.close()
            xbmc.sleep(200)

    def get_content(self, url):
        """The content assigned to exactly this folder and its scraper, or None."""
        rows = self._query("SELECT strContent, strScraper, exclude FROM path WHERE strPath=?", url)
        if not rows or not (rows[0][0] or rows[0][2]):
            return None
        content, scraper, excluded = rows[0]
        return {"content": "none" if excluded else content, "scraper": scraper}

    def _scraper(self, content):
        setting, fallback = SCRAPERS[content]
        for candidate in (self.get_setting(setting), fallback):
            try:
                details = rpc("Addons.GetAddonDetails", addonid=candidate, properties=["enabled"])
                if details["addon"]["enabled"]:
                    return candidate
            except (RpcError, KeyError, TypeError):
                continue
        raise RuntimeError("no scraper for " + content)

    def set_content(self, url, content, scan=False):
        """With scan Kodi queues a scan of this folder. Unlike VideoLibrary.Scan that never stops one that is running."""
        rpc("VideoLibrary.SetSourceContent", path=url, content=content, scraperid=self._scraper(content), refresh=scan)

    def restore_content(self, url, before):
        if before is None:
            rpc("VideoLibrary.SetSourceContent", path=url, content="none")
        elif before["content"] == "none":
            rpc("VideoLibrary.SetSourceContent", path=url, content="none", clearmode="exclude")
        else:
            rpc("VideoLibrary.SetSourceContent", path=url, content=before["content"], scraperid=before["scraper"])

    # Settings

    def get_setting(self, key):
        return rpc("Settings.GetSettingValue", setting=key)["value"]

    def set_setting(self, key, value):
        if rpc("Settings.SetSettingValue", setting=key, value=value) is not True:
            raise RuntimeError("Kodi refused the setting " + key)

    # Making new files take effect

    def register_sources(self, entries):
        """Tell the running Kodi about sources already on disk: (media, name, url, username, password).

        xbmcvfs.addSource is not part of Kodi, our patch 0200 adds it. Without it sources show up at the next start.
        """
        add = getattr(xbmcvfs, "addSource", None)
        if add is None:
            return False
        return all([add(*entry) for entry in entries])

    def credentials_live(self, url, username, password):
        """Whether the running Kodi can already open the folder without the login in the URL.

        Kodi reads passwords.xml once, on the first network access of the session (CPasswordManager::Load), so a file
        written later is not seen. In Kodi 22 opening any SMB file with an explicit login adds that login to the live
        cache (CSMBFile::Open calls SaveAuthenticatedURL), which avoids a restart. There is no such route for http and dav.
        """
        if not username:
            return True
        if self._opens(url):
            return True
        if url.startswith("smb:"):
            path = self._any_file(url, username, password)
            if path:
                handle = xbmcvfs.File(with_login(path, username, password))
                handle.close()
                return self._opens(url)
        return False

    @staticmethod
    def _opens(url):
        dirs, files = xbmcvfs.listdir(url)
        return bool(dirs or files)

    @staticmethod
    def _any_file(url, username, password):
        queue = [url]
        for _ in range(12):
            if not queue:
                return None
            here = queue.pop(0)
            dirs, files = xbmcvfs.listdir(with_login(here, username, password))
            if files:
                return media.child(here, files[0], folder=False)
            queue.extend(media.child(here, d) for d in dirs)
        return None

    def sources_visible(self, urls):
        """Whether the file views already show the sources. If not they appear at the next start."""
        known = set()
        for kind in ("video", "music"):
            try:
                known.update(s["file"] for s in rpc("Files.GetSources", media=kind).get("sources", []))
            except RpcError:
                pass
        return set(urls) <= known

    # Library

    @staticmethod
    def scanning(kind=""):
        """kind: video, music, or empty for either."""
        return xbmc.getCondVisibility("Library.IsScanning" + kind.capitalize())

    @staticmethod
    def scan(kind):
        """The whole library. Only call while no such scan runs: the same request stops one (LibraryBuiltins.cpp, UpdateLibrary)."""
        rpc("%s.Scan" % ("AudioLibrary" if kind == "music" else "VideoLibrary"), showdialogs=False)

    def not_in_library(self, files):
        """Which of these video files belong to no title."""
        known = set()
        for path, name in self._query(
                "SELECT path.strPath, files.strFilename FROM files JOIN path ON path.idPath = files.idPath WHERE files.idFile IN ("
                "SELECT idFile FROM movie UNION SELECT idFile FROM episode UNION SELECT idFile FROM musicvideo "
                "UNION SELECT idFile FROM videoversion)"):
            parts = name[len("stack://"):].split(" , ") if name.startswith("stack://") else [path + name]
            known.update(media.same(part.replace(",,", ",")) if len(parts) > 1 else media.same(part) for part in parts)
        return [file for file in files if media.same(file) not in known]

    def waiting_for_match(self):
        """Titles our scrapers added under their file name because TMDB did not answer: {("movie" or "tvshow", id)}."""
        return set(self._query(
            "SELECT media_type, media_id FROM uniqueid WHERE type = ? AND media_type IN ('movie', 'tvshow') "
            "UNION SELECT 'tvshow', episode.idShow FROM uniqueid JOIN episode ON episode.idEpisode = uniqueid.media_id "
            "WHERE uniqueid.type = ? AND uniqueid.media_type = 'episode'", PENDING, PENDING))

    def film_copies(self):
        """Every copy of each film that has several: {film: [FilmCopy]}."""
        several = ("SELECT idMedia FROM videoversion WHERE media_type = 'movie' AND itemType = 1 GROUP BY idMedia HAVING COUNT(1) > 1")
        details = {}
        for row in self._query("SELECT s.idFile, iStreamType, iVideoWidth, iVideoHeight, strSubtitleLanguage FROM videoversion v "
                               "JOIN streamdetails s ON s.idFile = v.idFile WHERE v.media_type = 'movie' AND v.idMedia IN (%s)" % several):
            details.setdefault(row[0], []).append(row[1:])
        films = {}
        for film, ident, folder, name, default, playcount, played, position in self._query(
                "SELECT v.idMedia, v.idFile, path.strPath, files.strFilename, movie.idFile = v.idFile, files.playCount, files.lastPlayed, "
                "(SELECT MAX(timeInSeconds) FROM bookmark WHERE bookmark.idFile = v.idFile AND bookmark.type = 1) "
                "FROM videoversion v JOIN movie ON movie.idMovie = v.idMedia JOIN files ON files.idFile = v.idFile "
                "JOIN path ON path.idPath = files.idPath WHERE v.media_type = 'movie' AND v.itemType = 1 AND v.idMedia IN (%s)" % several):
            # As CVideoDatabase::ConstructPath
            path = name if name.startswith("stack://") or folder.startswith("plugin://") else folder + name
            films.setdefault(film, []).append(FilmCopy(path, ident, bool(default), bool(playcount or position), played or "",
                                                       _details(details.get(ident))))
        return films

    def stream_details(self, path):
        """(width, height, subtitle languages or None) as far as Kodi has already looked inside the file."""
        folder, _, name = path.rpartition("/")
        return _details(self._query(
            "SELECT iStreamType, iVideoWidth, iVideoHeight, strSubtitleLanguage FROM path JOIN files ON files.idPath = path.idPath "
            "JOIN streamdetails ON streamdetails.idFile = files.idFile WHERE path.strPath = ? AND files.strFilename = ?", folder + "/", name))

    def find(self, words):
        """[(number of titles, address of the list)] for films and for series whose title has these words."""
        rule = {"field": "title", "operator": "contains", "value": [words]}
        out = []
        for method, key, folder in (("GetMovies", "movies", "movies"), ("GetTVShows", "tvshows", "tvshows")):
            total = rpc("VideoLibrary." + method, filter=dict(rule, value=words), limits={"start": 0, "end": 1})["limits"]["total"]
            query = json.dumps({"rules": {"and": [rule]}, "type": key}, separators=(",", ":"))
            out.append((total, "videodb://%s/titles/?xsp=%s" % (folder, quote(query))))
        return out

    @staticmethod
    def match_again(kind, ident):
        """Queued by Kodi. It keeps the title as it is if the scraper has no answer, and what was watched either way."""
        if kind == "movie":
            rpc("VideoLibrary.RefreshMovie", movieid=ident)
        else:
            rpc("VideoLibrary.RefreshTVShow", tvshowid=ident, refreshepisodes=True)

    @staticmethod
    def film_database_answers():
        answers = netcheck.reachable(TMDB)
        if answers:  # our scrapers stop asking for a minute after a failure (Online in lantern_fallback.py)
            xbmcgui.Window(10000).clearProperty("lantern_tmdb_down")
        return answers

    @staticmethod
    def playing():
        return xbmc.getCondVisibility("Player.HasMedia")

    @staticmethod
    def browse(url):
        xbmc.executebuiltin('ActivateWindow(videos,"%s",return)' % url.replace("\\", "\\\\").replace('"', '\\"'))

    @staticmethod
    def titles():
        """(number of titles, first playable item or None) from the library."""
        limits = {"start": 0, "end": 1}
        sort = {"method": "dateadded", "order": "descending"}
        total, first = 0, None
        for method, key, ident in (("GetMovies", "movies", "movieid"), ("GetEpisodes", "episodes", "episodeid"),
                                   ("GetMusicVideos", "musicvideos", "musicvideoid"), ("GetSongs", "songs", "songid")):
            library = "AudioLibrary." if method == "GetSongs" else "VideoLibrary."
            result = rpc(library + method, limits=limits, sort=sort, properties=["file"])
            total += result["limits"]["total"]
            if first is None and result.get(key):
                item = result[key][0]
                first = {"label": item["label"], "file": item["file"], "item": {ident: item[ident]}}
        return total, first

    @staticmethod
    def play(item):
        rpc("Player.Open", item=item["item"])

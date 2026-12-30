# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared by our two scrapers: answers from the file name when TMDB has none. Added by Lantern, not part of the Kodi add-ons."""
import glob
import json
import os
import re
import sqlite3
import time
import urllib.request
from collections import namedtuple
from urllib.error import HTTPError, URLError
from urllib.parse import unquote

import xbmcgui
import xbmcvfs

PENDING, UNMATCHED, NAME = "lantern.pending", "lantern.unmatched", "lantern.name"
HOST = "api.themoviedb.org"
TIMEOUT = 8       # seconds; a TV without internet must not wait long for every film
DOWN_SECONDS = 60  # after a failure, how long the next lookups are answered from the file name at once
DOWN = "lantern_tmdb_down"  # property of the home window: scrapers run in several interpreters
VIDEO = (".mkv", ".mp4", ".m4v", ".avi", ".mov", ".ts", ".m2ts", ".webm", ".mpg", ".mpeg", ".wmv", ".ogv", ".flv", ".strm", ".iso")


class Online:
    """Stands in for urlopen inside the TMDB clients, and remembers whether TMDB failed to answer."""

    def __init__(self):
        self.failed = False
        self.reason = ""

    def urlopen(self, request, timeout=TIMEOUT, **options):
        url = request if isinstance(request, str) else request.full_url
        tmdb = "//%s/" % HOST in url
        home = xbmcgui.Window(10000)
        if tmdb and time.time() - float(home.getProperty(DOWN) or 0) < DOWN_SECONDS:
            self.failed, self.reason = True, "the last try failed a moment ago"
            raise URLError(self.reason)
        try:
            return urllib.request.urlopen(request, timeout=min(timeout, TIMEOUT), **options)
        except HTTPError as err:
            # A refused key or too many requests is no answer either. 404 is one: that id does not exist.
            if tmdb and err.code != 404:
                self.failed, self.reason = True, "HTTP %d" % err.code
            raise
        except OSError as err:
            if tmdb:
                self.failed, self.reason = True, str(getattr(err, "reason", err))
                home.setProperty(DOWN, str(time.time()))
            raise err if isinstance(err, URLError) else URLError(err)


# What a title from a file name looks like in Kodi's id table: "2010|Sintel"

def pack(title, year):
    return "%s|%s" % (year or "", title)


def unpack(value):
    year, _, title = value.partition("|")
    return title, year if re.fullmatch(r"\d{4}", year) else ""


def ids_of(text):
    """The ids in a lookup string or uniqueIDs parameter; empty if it is something else."""
    try:
        ids = json.loads(text or "")
    except ValueError:
        return {}
    return ids if isinstance(ids, dict) else {}


def ours(ids):
    """(id type, value) if these ids come from a file name."""
    return next(((kind, ids[kind]) for kind in (PENDING, UNMATCHED) if ids.get(kind)), None)


# Episodes

Episode = namedtuple("Episode", "season number title date")
_NUMBER = r"([0-9]+)(?:(?:[a-i]|\.[1-9])(?![0-9]))?"
# After Kodi's own list, xbmc/settings/AdvancedSettings.cpp (m_tvshowEnumRegExps). Here every one that fits counts: Kodi decides which episode a
# file is and picks it from our answer, so one too many does no harm.
_BY_NUMBER = [re.compile(p, re.I) for p in (
    r"s([0-9]+)[ ._x-]*e" + _NUMBER + r"([^\\/]*)$",
    r"[\\._ -]?()e(?:p[ ._-]?)?" + _NUMBER + r"([^\\/]*)$",
    r"[\\/\._ \[\(-]([0-9]+)x" + _NUMBER + r"([^\\/]*)$",
    r"[\/._ -]p(?:ar)?t[_. -]()([ivx]+|[0-9]+)([._ -][^\/]*)$",
    r"[\\/\._ -]([0-9]+)([0-9][0-9])(?:(?:[a-i]|\.[1-9])(?![0-9]))?([\._ -][^\\/]*)$")]
_BY_DATE = (re.compile(r"([0-9]{4})[\.-]([0-9]{2})[\.-]([0-9]{2})"), re.compile(r"([0-9]{2})[\.-]([0-9]{2})[\.-]([0-9]{4})"))
_MORE = re.compile(r"[-_ex]+([0-9]{1,3})(?![0-9pi])", re.I)
_TECHNICAL = re.compile(r"\b(\d{3,4}[pi]|4k|uhd|hdr|web|web-?dl|webrip|blu-?ray|bdrip|brrip|hdtv|dvd|dvdrip|x26[45]|h ?26[45]|hevc|xvid|divx|"
                        r"proper|repack|multi|aac|ac3|dts)\b.*", re.I)
_ROMAN = {"i": 1, "v": 5, "x": 10}


def _roman(text):
    values = [_ROMAN[c] for c in text.lower()]
    return sum(-v if v < after else v for v, after in zip(values, values[1:] + [0]))


def _title(rest):
    """The name of the episode in what follows its number, if there is one."""
    text = re.sub(r"\.[a-z0-9]{2,4}\Z", "", rest, flags=re.I)
    text = re.sub(r"[\[(].*?[\])]", " ", text)
    text = _TECHNICAL.sub("", re.sub(r"[._]+", " ", text))
    text = re.sub(r"\s+", " ", text).strip(" -")
    return text if re.search(r"[^\W\d_]{2}", text) else ""


def episodes_in(path):
    """Everything this file could be, from its path below the show's folder."""
    path, found = "/" + path.lstrip("/"), {}
    for pattern in _BY_DATE:
        match = pattern.search(path)
        if match:
            a, b, c = match.groups()
            year, month, day = (a, b, c) if len(a) == 4 else (c, a, b)
            if 1 <= int(month) <= 12 and 1 <= int(day) <= 31:
                key = (int(year), int(month) * 100 + int(day))
                found.setdefault(key, Episode(*key, _title(path[match.end():]), "%s-%s-%s" % (year, month, day)))
    for pattern in _BY_NUMBER:
        match = pattern.search(path)
        if not match:
            continue
        season, number, rest = match.groups()
        season = int(season) if season else 1
        number = int(number) if number.isdigit() else _roman(number)
        # "S01E01E02" and "S01E01-E03" hold several.
        last, more = number, _MORE.match(rest)
        while more:
            if number < int(more.group(1)) <= number + 50:
                last = max(last, int(more.group(1)))
            rest = rest[more.end():]
            more = _MORE.match(rest)
        for each in range(number, last + 1):
            found.setdefault((season, each), Episode(season, each, _title(rest), ""))
    return list(found.values())


def show_folders(kind, value):
    """Folders that Kodi has linked to the show with this id. The show is in the database before Kodi asks for its episodes."""
    files = glob.glob(os.path.join(glob.escape(xbmcvfs.translatePath("special://database/")), "MyVideos*.db"))
    versions = [(int(m.group(1)), f) for f in files for m in [re.search(r"MyVideos(\d+)\.db\Z", f)] if m]
    if not versions:
        return []
    path = max(versions)[1].replace("%", "%25").replace("?", "%3f").replace("#", "%23")
    for left in reversed(range(10)):
        try:
            return _linked(path, kind, value)
        except sqlite3.OperationalError:  # Kodi may be writing
            if not left:
                raise
        time.sleep(0.2)


def _linked(path, kind, value):
    db = sqlite3.connect("file:%s?mode=ro" % path, uri=True, timeout=10)
    try:
        return [row[0] for row in db.execute(
            "SELECT DISTINCT path.strPath FROM uniqueid JOIN tvshowlinkpath ON tvshowlinkpath.idShow = uniqueid.media_id "
            "JOIN path ON path.idPath = tvshowlinkpath.idPath "
            "WHERE uniqueid.media_type = 'tvshow' AND uniqueid.type = ? AND uniqueid.value = ?", (kind, value))]
    finally:
        db.close()


def episodes_of(kind, value, folders=500):
    """{(season, number): Episode} for the video files of a show."""
    found = {}
    queue = [(root, "") for root in show_folders(kind, value)]
    while queue and folders:
        folders -= 1
        url, below = queue.pop(0)
        encoded = not url.startswith(("smb:", "nfs:", "/"))
        dirs, files = xbmcvfs.listdir(url)
        for name in files:
            plain = unquote(name) if encoded else name
            if plain.lower().endswith(VIDEO):
                for episode in episodes_in(below + plain):
                    found.setdefault((episode.season, episode.number), episode)
        queue.extend((url + name + "/", below + (unquote(name) if encoded else name) + "/") for name in dirs if not name.startswith("."))
    return found

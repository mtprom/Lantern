"""Lantern's catalog model, playback links and short-lived, per-profile cache."""
import json
import os
import sqlite3
import time
import uuid
from contextlib import closing
from datetime import date
from urllib.parse import urlencode

BASE = "plugin://plugin.video.lantern/?"
ENGINE = "plugin://plugin.video.umbrella/?"
CATEGORIES = (("Trending", "trending"), ("Popular", "popular"), ("Recently Released", "recent"),
              ("Top Rated", "rated"), ("Genres", "genre"), ("Years", "year"),
              ("Streaming Services", "service"), ("Languages", "language"),
              ("Most Watched", "watched"), ("Upcoming", "upcoming"))
GENRES = {16: "Animation", 35: "Comedy", 80: "Crime", 99: "Documentary", 18: "Drama",
          10751: "Family", 9648: "Mystery", 37: "Western"}
MOVIES = {28: "Action", 12: "Adventure", 14: "Fantasy", 36: "History", 27: "Horror", 10402: "Music",
          10749: "Romance", 878: "Science Fiction", 10770: "TV Movie", 53: "Thriller", 10752: "War"}
SHOWS = {10759: "Action & Adventure", 10762: "Kids", 10763: "News", 10764: "Reality",
         10765: "Sci-Fi & Fantasy", 10766: "Soap", 10767: "Talk", 10768: "War & Politics"}
LANGUAGES = {"en": "English", "es": "Spanish", "fr": "French", "de": "German", "it": "Italian",
             "hi": "Hindi", "ja": "Japanese", "ko": "Korean", "zh": "Chinese", "pt": "Portuguese",
             "ar": "Arabic", "sv": "Swedish", "da": "Danish", "nl": "Dutch", "ru": "Russian"}
SERVICES = {8: "Netflix", 9: "Prime Video", 337: "Disney+", 1899: "HBO Max", 15: "Hulu",
            350: "Apple TV", 531: "Paramount+", 386: "Peacock", 283: "Crunchyroll"}
HOME = {"movies": ("movie", "trending"), "tvshows": ("tv", "trending"),
        "popular_movies": ("movie", "popular"), "popular_tvshows": ("tv", "popular"),
        "recent_movies": ("movie", "recent")}


def choices(kind):
    genres = GENRES.copy()
    if kind != "tv":
        genres.update(MOVIES)
    if kind != "movie":
        genres.update(SHOWS)
    return {"genre": dict(sorted(genres.items(), key=lambda pair: pair[1])),
            "year": {y: str(y) for y in range(date.today().year + 1, 1899, -1)},
            "language": LANGUAGES, "service": SERVICES}


def key(item):
    return ".".join(str(item[k]) for k in ("kind", "tmdb", "season", "episode") if k in item)


def identity(item):
    return {k: item[k] for k in ("kind", "tmdb", "season", "episode") if k in item}


def link(item, action="details"):
    return BASE + urlencode(dict(identity(item), action=action, percent=item.get("percent", 0)))


def playback(item, manual=False, prefetch=False):
    params = {k: item[k] for k in ("title", "year", "tmdb", "tvdb", "imdb", "tvshowtitle",
                                   "season", "episode", "premiered") if k in item}
    meta = dict(item, mediatype=item["kind"])
    for field in ("seasons", "cast", "genres", "kind", "watched"):
        meta.pop(field, None)
    params.update(action="lantern_prefetch" if prefetch else "play_Item",
                  meta=json.dumps(meta, separators=(",", ":")), select=0 if manual else 1)
    return ENGINE + urlencode(params)


def combine(progress, upcoming):
    seen, output = set(), []
    for item in progress + upcoming:
        k = key(item)
        if k not in seen:
            output.append(item)
            seen.add(k)
    return output


def matches(item, filters):
    return (("genre" not in filters or filters["genre"] in item.get("genres", []))
            and ("year" not in filters or str(filters["year"]) == str(item.get("year")))
            and ("language" not in filters or filters["language"] == item.get("language")))


def summary(item):
    fields = []
    if item.get("kind") == "episode":
        fields.append("S%02d E%02d" % (int(item["season"]), int(item["episode"])))
    if item.get("year"):
        fields.append(str(item["year"]))
    if item.get("duration"):
        fields.append("%d min" % (int(item["duration"]) // 60))
    if item.get("rating"):
        fields.append("%.1f / 10" % float(item["rating"]))
    fields.extend(item.get("genre", [])[:2])
    if item.get("watched"):
        fields.append("Watched")
    return "   •   ".join(fields)


class Cache:
    """Separate Kodi interpreters share three short work leases, never a network transaction."""
    def __init__(self, directory, account):
        os.makedirs(directory, exist_ok=True)
        self.path = os.path.join(directory, "catalog.db")
        self.account = account
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS cache (key TEXT PRIMARY KEY, expires REAL, data TEXT)")
            db.execute("CREATE TABLE IF NOT EXISTS pending (key TEXT PRIMARY KEY, owner TEXT, until REAL)")
            db.execute("DELETE FROM cache WHERE expires < ? AND key != 'recent'", (time.time()-86400,))

    def recent(self, term=None):
        with closing(sqlite3.connect(self.path)) as db, db:
            row = db.execute("SELECT data FROM cache WHERE key='recent'").fetchone()
            items = json.loads(row[0]) if row else []
            if term is not None:
                items = ([term] + [q for q in items if q.casefold() != term.casefold()])[:12] if term else []
                db.execute("REPLACE INTO cache VALUES ('recent', 0, ?)", (json.dumps(items),))
            return items

    def clear_personal(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DELETE FROM cache WHERE key LIKE 'private:%'")

    def fetch(self, request, loader, wait, renewed="", played=""):
        public = request["command"] == "catalog" and request.get("feed") != "search"
        ttl = 3600 if public else 60
        # A refresh should force one new request while retaining the offline fallback.
        cutoff = int(renewed or 0) / 1e9
        if not public:
            cutoff = max(cutoff, int(played or 0) / 1e9)
        prefix = "public:" if public else "private:%s:" % self.account
        name = prefix + json.dumps(request, sort_keys=True)
        owner = uuid.uuid4().hex
        deadline = time.monotonic() + 35
        while True:
            now = time.time()
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute("SELECT expires, data FROM cache WHERE key=?", (name,)).fetchone()
                if row and row[0] > now and row[0] - ttl >= cutoff:
                    return json.loads(row[1])
                db.execute("DELETE FROM pending WHERE until < ?", (now,))
                if db.execute("SELECT COUNT(*) FROM pending").fetchone()[0] < 3:
                    if db.execute("INSERT OR IGNORE INTO pending VALUES (?, ?, ?)",
                                  (name, owner, now + 32)).rowcount:
                        break
            if wait(0.1) or time.monotonic() >= deadline:
                if row:
                    return json.loads(row[1])
                raise TimeoutError()
        try:
            result = loader(request)
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("REPLACE INTO cache VALUES (?, ?, ?)", (name, now + ttl, json.dumps(result)))
            return result
        except (RuntimeError, TimeoutError):
            if row:
                return json.loads(row[1])
            raise
        finally:
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("DELETE FROM pending WHERE owner=?", (owner,))

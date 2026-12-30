"""What the add-on keeps: the playlist address and the channels read from it. Pure standard library.

Both files are private: the address and most stream addresses hold the login of the customer.
playlist.json is also written by the setup add-on (lantern/livetv.py there) when a phone sends an address.
"""
import hashlib
import json
import os
import sqlite3
import tempfile
import time

ADDRESS, CACHE = "playlist.json", "channels.db"
FRESH = 6 * 3600     # seconds a list is used without asking the server
PAUSE = 10 * 60      # seconds after a failure before the server is asked again
LAYOUT = 1

_TABLES = """
CREATE TABLE about (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE channel (n INTEGER PRIMARY KEY, id TEXT UNIQUE, name TEXT, folded TEXT, logo TEXT, url TEXT, headers TEXT);
CREATE TABLE grp (g INTEGER PRIMARY KEY, id TEXT UNIQUE, name TEXT);
CREATE TABLE member (g INTEGER, n INTEGER, PRIMARY KEY (g, n)) WITHOUT ROWID;
"""


def _replace(folder, name, fill):
    """Write a private file completely, then put it in place."""
    os.makedirs(folder, mode=0o700, exist_ok=True)
    handle, path = tempfile.mkstemp(prefix=".new-", dir=folder)  # mode 600
    os.close(handle)
    try:
        fill(path)
        with open(path, "rb") as done:
            os.fsync(done.fileno())
        os.replace(path, os.path.join(folder, name))
    except BaseException:
        os.unlink(path)
        raise


def _fingerprint(address):
    return hashlib.sha256(address.encode("utf-8", "replace")).hexdigest()


class Store:
    def __init__(self, folder, clock=time.time):
        self.folder, self.clock = folder, clock

    def _path(self, name):
        return os.path.join(self.folder, name)

    # The address

    def address(self):
        try:
            with open(self._path(ADDRESS), "rb") as source:
                data = json.loads(source.read(64 * 1024))
            address = data["address"]
        except (OSError, ValueError, KeyError, TypeError):
            return None
        return address if isinstance(address, str) and address else None

    def save_address(self, address):
        data = json.dumps({"version": 1, "address": address}).encode()

        def fill(path):
            with open(path, "wb") as out:
                out.write(data)
        _replace(self.folder, ADDRESS, fill)

    def forget(self):
        """Also removes what an interrupted write left behind."""
        try:
            names = os.listdir(self.folder)
        except OSError:
            return
        for name in names:
            if name.startswith((ADDRESS, CACHE, ".new-", ".lantern-")):
                os.unlink(self._path(name))

    # The channels

    def save_channels(self, address, channels):
        """channels may be a generator; what it raises leaves the old list in place. Returns the number of channels."""
        def fill(path):
            db = sqlite3.connect(path)
            try:
                db.execute("PRAGMA journal_mode=OFF")
                db.execute("PRAGMA synchronous=OFF")  # _replace syncs the finished file
                db.executescript(_TABLES)
                groups = {}

                def rows():
                    for n, channel in enumerate(channels):
                        for name in channel.groups or ("",):
                            g = groups.setdefault(name, len(groups))
                            members.append((g, n))
                        yield (n, channel.id, channel.name, channel.name.casefold(), channel.logo, channel.url,
                               json.dumps(channel.headers))
                members = []
                db.executemany("INSERT INTO channel VALUES (?,?,?,?,?,?,?)", rows())
                db.executemany("INSERT INTO grp VALUES (?,?,?)",
                               [(g, hashlib.sha256(name.encode("utf-8", "replace")).hexdigest()[:16], name)
                                for name, g in groups.items()])
                db.executemany("INSERT INTO member VALUES (?,?)", members)
                db.executemany("INSERT INTO about VALUES (?,?)", [
                    ("layout", LAYOUT), ("of", _fingerprint(address)), ("read", self.clock()), ("tried", 0)])
                db.commit()
            finally:
                db.close()
        _replace(self.folder, CACHE, fill)

    def channels(self, address):
        """The saved list of this playlist, or None."""
        try:
            saved = Channels(self._path(CACHE), self.clock)
            if saved.about.get("layout") == str(LAYOUT) and saved.about.get("of") == _fingerprint(address):
                return saved
            saved.close()
        except sqlite3.Error:
            pass
        return None


class Channels:
    def __init__(self, path, clock):
        self._clock = clock
        uri = path.replace("%", "%25").replace("?", "%3f").replace("#", "%23")
        self._db = sqlite3.connect("file:%s?mode=rw" % uri, uri=True, timeout=5)
        try:
            self.about = {key: str(value) for key, value in self._db.execute("SELECT key, value FROM about")}
            self.total = self._db.execute("SELECT COUNT(*) FROM channel").fetchone()[0]
        except sqlite3.Error:
            self._db.close()
            raise

    def close(self):
        self._db.close()

    @property
    def age(self):
        """Seconds since the list was read. None if the clock says that this is in the future."""
        age = self._clock() - float(self.about["read"])
        return age if age >= 0 else None

    @property
    def due(self):
        """Whether to ask the server for a new list now."""
        if self.age is not None and self.age < FRESH:
            return False
        return not 0 <= self._clock() - float(self.about["tried"]) < PAUSE

    def failed(self):
        self.about["tried"] = str(self._clock())
        with self._db:
            self._db.execute("UPDATE about SET value=? WHERE key='tried'", (self.about["tried"],))

    def groups(self):
        """[(id, name, number of channels)] in the order of the playlist; the name is empty for channels without a group."""
        return self._db.execute("SELECT grp.id, grp.name, COUNT(*) FROM grp JOIN member USING (g) GROUP BY g ORDER BY g").fetchall()

    def page(self, start, size, group=None, words=None):
        """(number of matches, [(id, name, logo)])"""
        source, values = "channel", []
        if group is not None:
            source, values = "grp JOIN member USING (g) JOIN channel USING (n) WHERE grp.id = ?", [group]
        elif words is not None:
            wanted = words.casefold().split() or [""]
            source = "channel WHERE " + " AND ".join("instr(folded, ?)" for _ in wanted)
            values = wanted
        total = self._db.execute("SELECT COUNT(*) FROM " + source, values).fetchone()[0]
        rows = self._db.execute("SELECT channel.id, channel.name, logo FROM %s ORDER BY n LIMIT ? OFFSET ?" % source,
                                values + [size, start]).fetchall()
        return total, rows

    def get(self, ident):
        """(name, logo, url, headers) or None"""
        row = self._db.execute("SELECT name, logo, url, headers FROM channel WHERE id = ?", (ident,)).fetchone()
        return row and (row[0], row[1], row[2], json.loads(row[3]))

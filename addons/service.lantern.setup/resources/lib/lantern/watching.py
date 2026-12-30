"""What Continue Watching shows: things that were stopped half way, and the next episode of a series. Pure."""
import math
from collections import namedtuple

from . import versions

LIMIT = 12
Card = namedtuple("Card", "date key kind title tag meta left percent art path")


def _minutes(seconds):
    return max(1, math.ceil(seconds / 60))


def _runtime(seconds):
    hours, minutes = divmod(_minutes(seconds), 60)
    return " ".join(part for part in ("%dh" % hours if hours else "", "%dm" % minutes if minutes else "") if part)


def picture(art, *names):
    return next((art[n] for n in names if art.get(n)), "")


def _progress(row):
    """(position, total) of something stopped half way, or None."""
    resume = row.get("resume") or {}
    position, total = resume.get("position") or 0, resume.get("total") or 0
    return (position, total) if 0 < position < total else None


def _left(progress, words):
    if not progress:
        return words["next"], "0"
    position, total = progress
    return words["left"] % _minutes(total - position), str(min(99, max(1, round(100 * position / total))))


def film(row, words):
    progress = _progress(row)
    if not progress:
        return None
    left, percent = _left(progress, words)
    year = str(row.get("year") or "")
    return Card(row.get("lastplayed") or "", ("movie", row["movieid"]), words["movie"], row["title"], year,
                "   •   ".join(p for p in (year, _runtime(progress[1])) if p), left, percent,
                picture(row.get("art") or {}, "fanart", "landscape", "thumb", "poster"), row["file"])


def groups(shows):
    """The library entries of every series that was started and is not finished, the one watched last first: [[tvshowid]].

    The same series in two folders can be two entries. One of them may be watched to its end while the other goes on.
    """
    found, known, titles = [], {}, {}
    for show in shows:
        ids = {(kind, value) for kind, value in (show.get("uniqueid") or {}).items() if kind in ("tvdb", "tmdb", "imdb") and value}
        title = show["title"].casefold(), show.get("year") or 0
        group = next((known[i] for i in sorted(ids) if i in known), None)
        if group is None:
            group = titles.get(title)
            if group and any(kind == other and value != another for kind, value in ids for other, another in group["ids"]):
                group = None  # two series of one name
        if group is None:
            group = {"ids": set(), "shows": []}
            found.append(group)
        group["shows"].append(show)
        group["ids"] |= ids
        known.update(dict.fromkeys(ids, group))
        titles.setdefault(title, group)

    def total(group, field):
        return sum(show.get(field) or 0 for show in group["shows"])

    def played(group):
        return max(show.get("lastplayed") or "" for show in group["shows"])
    started = [g for g in found if (played(g) or total(g, "watchedepisodes")) and total(g, "watchedepisodes") < total(g, "episode")]
    return [[show["tvshowid"] for show in g["shows"]] for g in sorted(started, key=played, reverse=True)]


def _place(row):
    return row["season"], row["episode"]


def _next(rows, last, look):
    """The row to go on with after the last one: of the first episode not seen in any copy. None at the end."""
    seen = {_place(r) for r in rows if r.get("playcount")}
    later = [r for r in rows if _place(r) > _place(last) and _place(r) not in seen and (last["season"] or not r["season"])]
    first = min(map(_place, later), default=None)
    copies = {r["file"]: r for r in later if _place(r) == first}
    stopped = [r for r in copies.values() if _progress(r)]
    if stopped or not copies:
        return max(stopped, key=lambda r: r.get("lastplayed") or "", default=None)
    return copies[versions.following(last["file"], [versions.Copy(path) for path in copies], look).path]


def series(rows, words, look=lambda copy: copy):
    """The card of one series, from the rows of all its episodes in every copy."""
    played = [r for r in rows if r.get("lastplayed") and (r.get("playcount") or _progress(r))]
    if not played:
        return None
    last = max(played, key=lambda r: (r["lastplayed"], _place(r), bool(_progress(r))))
    if _progress(last):
        row = min((r for r in rows if r["file"] == last["file"]), key=_place)  # one file can hold two episodes
    else:
        if not last["season"]:  # after a special the series goes on where it was
            regular = series([r for r in rows if r["season"]], words, look)
            if regular:
                return regular._replace(date=last["lastplayed"])
        row = _next(rows, last, look)
        if row is None:
            return None
    progress = _progress(row)
    left, percent = _left(progress, words)
    tag = "S%d E%d" % _place(row)
    seconds = progress[1] if progress else row.get("runtime") or 0
    return Card(last["lastplayed"], ("episode", row["episodeid"]), words["series"], row["showtitle"], tag,
                "   •   ".join(p for p in (tag, row["title"], _runtime(seconds) if seconds else "") if p), left, percent,
                picture(row.get("art") or {}, "tvshow.fanart", "fanart", "thumb", "tvshow.poster"), row["file"])


def name_of(card):
    """What a removed title is remembered by. Numbers and files can change."""
    return "%s %s %s" % (card.key[0], card.title.casefold(), card.tag if card.key[0] == "movie" else "")


def is_removed(card, removed):
    """removed: {name: when it was last played at that time}. Playing it again brings it back."""
    return card.date <= removed.get(name_of(card), "")


def cards(films, shows, words, look=lambda copy: copy, removed=None):
    """films: rows. shows: gives a list of episode rows for every series, the one watched last first, and is read only as far as needed."""
    removed = removed or {}
    found = [card for card in (film(row, words) for row in films) if card and not is_removed(card, removed)]
    count = 0
    for rows in shows:
        card = series(rows, words, look)
        if card and not is_removed(card, removed):
            found.append(card)
            count += 1
            if count == LIMIT:
                break
    return sorted(found, key=lambda c: c.date, reverse=True)[:LIMIT]


FIELDS = ("path", "title", "tag", "meta", "left", "percent", "kind", "art")


def strings(shown):
    """The skin settings of the row (see LnContinueItem in Includes_Lantern.xml). "" removes one."""
    out = {}
    for n in range(1, LIMIT + 1):
        card = shown[n - 1] if n <= len(shown) else None
        for field in FIELDS:
            out["cw.%d.%s" % (n, field)] = str(getattr(card, field)) if card else ""
    return out

"""Decide what a folder holds and find something to play. Works on any function that lists a folder."""
import re
import time
from urllib.parse import quote, unquote

VIDEO = (".mkv", ".mp4", ".m4v", ".avi", ".mov", ".ts", ".m2ts", ".webm", ".mpg", ".mpeg", ".wmv", ".ogv", ".flv")
AUDIO = (".mp3", ".flac", ".m4a", ".ogg", ".opus", ".wav", ".wma", ".aac", ".ape", ".dsf")

_NAMES = (
    ("musicvideos", re.compile(r"\bmusic ?(videos?|clips?)\b|\bconcerts?\b", re.I)),
    ("tvshows", re.compile(r"\b(tv|series|shows|episodes|serien?|séries|anime|television)\b|\btv ?(shows?|series)\b", re.I)),
    ("movies", re.compile(r"\b(movies?|films?|filme|cinema|películas|peliculas)\b", re.I)),
    ("music", re.compile(r"\b(music|musik|musique|música|musica|albums?|songs|audio)\b", re.I)),
)
_EPISODE = re.compile(r"\bs\d{1,2}[ ._-]?e\d{1,3}\b|\b\d{1,2}x\d{2,3}\b", re.I)
_SEASON = re.compile(r"\A(season|series|staffel|saison|temporada)[ ._-]?\d+\Z|\Aspecials\Z", re.I)
_EXTRA = re.compile(r"\b(samples?|trailers?|extras?|featurettes?|behind the scenes)\b", re.I)


def _words(name):
    return re.sub(r"[._\-]+", " ", name)


def by_name(name):
    if re.search(r"\b(19|20)\d\d\b", name):  # "Music and Lyrics (2007)" is a film, not a folder of music
        return None
    for content, pattern in _NAMES:
        if pattern.search(_words(name)):
            return content
    return None


def child(url, name, folder=True):
    """URL of an item as returned by a listing (Kodi returns http and dav names still encoded)."""
    if not url.startswith(("smb:", "nfs:")):
        name = quote(name, safe="%:@!$&'()*+,=~-._")
    return url + name + ("/" if folder else "")


def title_of(url):
    name = url.rstrip("/").rsplit("/", 1)[-1]
    if not url.startswith(("smb:", "nfs:")):
        name = unquote(name)
    return name


def is_video(name):
    return name.lower().endswith(VIDEO)


def _natural(name):
    return [(0, int(t), "") if t.isdecimal() else (1, 0, t.lower()) for t in re.split(r"(\d+)", name) if t]


def _visible(names):
    return sorted((n for n in names if n and not n.startswith((".", "@", "#", "$"))), key=_natural)


def _look(lister, url, listing, budget, depth):
    dirs, files = listing
    score = {"tvshows": 0, "movies": 0, "music": 0}
    for name in files:
        if is_video(name):
            score["tvshows" if _EPISODE.search(name) else "movies"] += 1
        elif name.lower().endswith(AUDIO):
            score["music"] += 1
    if any(_SEASON.match(d) for d in dirs):
        score["tvshows"] += 5
    if depth:
        for name in _visible(dirs)[:3]:
            if budget[0] <= 0:
                break
            budget[0] -= 1
            below = _look(lister, child(url, name), lister(child(url, name)), budget, depth - 1)
            for key in score:
                score[key] += below[key]
    return score


def _best(score):
    top = max(score, key=lambda k: score[k])
    return top if score[top] else None


def split_mixed(lister, url, listing, budget=24):
    """Work out bindings for a folder of unknown content: a list of (url, content)."""
    dirs, files = listing
    whole = by_name(title_of(url))
    if whole:
        return [(url, whole)]
    budget = [budget]
    found = []
    for name in _visible(dirs):
        kind = by_name(name)
        if kind is None and budget[0] > 0:
            budget[0] -= 1
            path = child(url, name)
            kind = _best(_look(lister, path, lister(path), budget, 2))
            found.append((path, kind, False))
        else:
            found.append((child(url, name), kind, True))
    kinds = {kind for _, kind, _ in found if kind}
    own = _best(_look(lister, url, ([], files), budget, 0))
    if not any(named and kind for _, kind, named in found) and len(kinds | ({own} if own else set())) <= 1:
        # Every folder looks alike, so this is simply a folder of films, shows or albums.
        return [(url, own or (kinds.pop() if kinds else "movies"))]
    out = [(path, kind) for path, kind, _ in found if kind]
    if own and own != "music":
        # Loose files next to the folders: bind the parent too. A folder with its own content overrides the parent.
        out = [(url, own)] + [(path, kind) for path, kind in out if kind != own]
    return out


def first_video(lister, urls, seconds=10.0, folders=60, stop=lambda: False):
    """The first playable file under the given folders, breadth first, or None."""
    deadline = time.monotonic() + seconds
    queue = list(urls)
    while queue and folders > 0 and time.monotonic() < deadline and not stop():
        url = queue.pop(0)
        folders -= 1
        try:
            dirs, files = lister(url)
        except Exception:  # a folder we may not read is not a reason to give up on the others
            continue
        for name in _visible(files):
            if is_video(name) and not _EXTRA.search(_words(name)):
                return child(url, name, folder=False)
        queue.extend(child(url, d) for d in _visible(dirs) if not _EXTRA.search(_words(d)))
    return None


def videos(lister, urls, seconds=90.0, folders=5000, stop=lambda: False):
    """(every video file under the given folders, whether all folders were looked at). Leaves out what Kodi's scan leaves out."""
    deadline = time.monotonic() + seconds
    queue, seen, out, complete = list(urls), set(urls), [], True
    while queue:
        if stop() or len(seen) > folders or time.monotonic() > deadline:
            return out, False
        url = queue.pop()
        try:
            dirs, files = lister(url)
        except Exception:
            complete = False
            continue
        out += [child(url, n, folder=False) for n in _visible(files) if is_video(n) and not _EXTRA.search(_words(n))]
        for name in _visible(dirs):
            below = child(url, name)
            if below not in seen and not _EXTRA.search(_words(name)) and name.upper() not in ("BDMV", "VIDEO_TS"):
                seen.add(below)
                queue.append(below)
    return out, complete


def same(url):
    """Equal for two spellings of one address: Kodi stores http and dav addresses with escapes of its own choice."""
    return unquote(url).casefold()

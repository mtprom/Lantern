"""Chooses between several files of the same film or episode. Pure: works on names and on what Kodi or probe.py knows.

Only files that are already in Kodi's own library are compared.
"""
import re
from collections import namedtuple
from urllib.parse import unquote

from .media import VIDEO

# languages: of the subtitles, None if nobody looked inside the file. sidecars: subtitle files next to it.
Copy = namedtuple("Copy", "path width height languages sidecars", defaults=(0, 0, None, ()))

SUBTITLES = (".srt", ".ass", ".ssa", ".sub", ".vtt", ".smi")
ENGLISH = {"en", "eng", "english"}
# 1080p first. Then what a full HD screen shows well without the load of 4K, then 4K, then anything.
ORDER = {"1080": 0, "720": 1, "2160": 2, None: 3, "sd": 4}
CONFIRMED, HINTED, UNKNOWN = 0, 1, 2

_INSIDE = re.compile(r"(?:bluray|udf|iso9660|zip|rar|archive)://([^/]+)")
_DISC = re.compile(r"(?i)/(?:BDMV|VIDEO_TS)(?:/.*)?\Z")
_EXTENSION = re.compile(r"(?i)\.(?!(?:\d{3,4}[pi]|[xh]26[45]|hevc|avc|av1|web|uhd|4k)\Z)(?=[a-z0-9]*[a-z])[a-z0-9]{2,5}\Z")  # not of a disc folder
_SPLIT = re.compile(r"[^a-z0-9]+")
_EPISODE = re.compile(r"(?i)(?<![a-z0-9])(?:s\d{1,3}[ ._-]*e\d{1,4}(?:[ ._-]*e?\d{1,4}(?!\d|[pi]\b))*|\d{1,2}x\d{2,3})(?![a-z0-9])")
# The first of these words ends the title. What follows names the set: 1080p.WEB.x264-GROUP
_QUALITY = re.compile(r"(?i)(?<![a-z0-9])(?:\d{3,4}[pi]|4k|uhd|web|webrip|web-?dl|blu-?ray|bdrip|brrip|dvd|dvdrip|hdtv|remux|x26[45]|h[ .]?26[45]|hevc|avc|av1|xvid)(?![a-z0-9])")
# Words that differ between the files of one set: a checksum, a corrected release.
_SINGLE = re.compile(r"[0-9a-f]{8}|proper|repack|rerip|internal")
_HINTS = (re.compile(r"(?<![a-z])(?:e|eng|english)[ ._-]?subs?(?![a-z])"), re.compile(r"(?<![a-z])subs?[ ._-](?:en|eng|english)(?![a-z])"),
          re.compile(r"(?<![a-z])m(?:ulti)?[ ._-]?subs?(?![a-z])"))


def container(path):
    """The file or disc folder on the server: the first part of a stack, the image that a bluray:// address points into."""
    if path.startswith("stack://"):
        path = path[len("stack://"):].split(" , ")[0].replace(",,", ",")
    while True:
        inner = _INSIDE.match(path)
        if not inner:
            return _DISC.sub("", path).rstrip("/")
        path = unquote(inner.group(1))


def split(path):
    """(folder, name without extension) of a path or address."""
    inside = container(path)
    if inside.startswith(("http:", "https:", "dav:", "davs:")):  # Kodi keeps these encoded
        inside = unquote(inside)
    folder, _, name = inside.replace("\\", "/").rpartition("/")
    return folder, _EXTENSION.sub("", name)


def resolution(copy):
    """1080, 720, 2160, sd or None. The picture counts, the name only if the picture is unknown. Films are often cropped,
    so either side is enough."""
    if copy.width or copy.height:
        for name, width, height in (("2160", 2600, 1500), ("1080", 1700, 900), ("720", 1100, 640)):
            if copy.width >= width or copy.height >= height:
                return name
        return "sd"
    for words in _names(copy.path):
        for name, known in (("2160", {"2160p", "4k", "uhd"}), ("1080", {"1080p", "1080i", "fhd"}), ("720", {"720p", "720i"}),
                            ("sd", {"480p", "576p", "360p", "dvdrip", "xvid"})):
            if known & _words(words):
                return name
    return None


def _names(path):
    """The name of the file, then of its folder, which often says what the name leaves out."""
    folder, name = split(path)
    return name, folder.rpartition("/")[2]


def _words(text):
    return {w for w in _SPLIT.split(text.lower()) if w}


def names(files):
    """What own_subtitles needs to know of a folder: (names of the videos, [(subtitle file, name)])."""
    videos = {split(f)[1].casefold() for f in files if f.lower().endswith(VIDEO)}
    return videos, [(f, split(f)[1].casefold()) for f in files if f.lower().endswith(SUBTITLES)]


def own_subtitles(path, folder):
    """The subtitle files of a video in a folder. "Film 1080p.srt" is not one of "Film.mkv" if there is a "Film 1080p.mkv"."""
    name = split(path)[1].casefold()
    found = [(f, stem) for f, stem in folder[1] if _extends(stem, name)]
    longer = [v for v in folder[0] if len(v) > len(name) and v.startswith(name)] if found else ()
    return [f for f, stem in found if not any(_extends(stem, v) for v in longer)]


def _extends(stem, name):
    return stem.startswith(name) and not stem[len(name):len(name) + 1].isalnum()


def english_subtitles(copy):
    if ENGLISH & {str(lang).lower().partition("-")[0] for lang in copy.languages or ()}:
        return CONFIRMED
    name = split(copy.path)[1].lower()
    plain = False
    for sidecar in copy.sidecars:
        rest = _words(split(sidecar)[1].lower()[len(name):])
        if ENGLISH & rest and "forced" not in rest:  # forced: only what is foreign in the film
            return CONFIRMED
        plain = plain or not rest
    if plain or any(hint.search(name) for hint in _HINTS):
        return HINTED
    return UNKNOWN


def rank(copy):
    """Lower is better."""
    return ORDER[resolution(copy)], english_subtitles(copy)


def best(copies, current=None):
    """The preferred copy. Between equals the current one stays, so that a choice does not flip."""
    return min(copies, key=lambda c: (rank(c), c.path != current, c.path))


def _release(path):
    """The words that name the set a file came in, without title and episode."""
    for text in _names(path):
        episode = _EPISODE.search(text)
        rest = text[episode.end():] if episode else text
        quality = _QUALITY.search(rest)
        if quality:
            return tuple(w for w in _SPLIT.split(rest[quality.start():].lower()) if w and not _SINGLE.fullmatch(w))
    return ()


def _place(path):
    """The folder of the series: the folder of the file, or the one above it if that is a season."""
    folder = split(path)[0]
    parent, _, last = folder.rpartition("/")
    return parent if re.match(r"(?i)(?:(?:season|series|staffel|saison|temporada|s)[ ._-]*\d+|specials?)\Z", last) else folder


def _likeness(one, other):
    """0 to 2.5: the same folder counts as much as the same name."""
    def common(first, second):
        return len(first & second) / max(1, len(first | second))
    name, folder, name2, folder2 = (_words(_EPISODE.sub(" ", text)) for path in (one, other) for text in _names(path))
    return (_place(one) == _place(other)) + common(name, name2) + common(folder, folder2) / 2


def following(played, copies, look=lambda copy: copy):
    """The copy of the next episode that belongs with the one just played.

    The same set wins, whatever its quality, because that is what the viewer chose or was given. Without one the closest
    name and folder do, and the usual order decides between equals. Only those are looked at: look(copy) may be slow.
    """
    release = _release(played)
    same = [c for c in copies if release and _release(c.path) == release] or copies
    likeness = {c.path: _likeness(played, c.path) for c in same}
    close = [c for c in same if likeness[c.path] > max(likeness.values()) - 0.05]
    return best([look(c) for c in close]) if len(close) > 1 else close[0]

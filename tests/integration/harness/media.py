"""Synthetic media library: ffmpeg test patterns plus Kodi NFO files. Nothing is downloaded."""
import hashlib
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from xml.sax.saxutils import escape

MOVIES = [("Test Pattern One", 2001), ("Größe & Maß", 2002), ("Second Signal", 2003)]
SHOW = "Colour Bars"
EPISODES = [(1, 1, "Pilot Tone"), (1, 2, "Interlace")]
DURATION = 60

_ENCODE = [
    "-f", "lavfi", "-i", f"testsrc2=size=320x180:rate=12:duration={DURATION}",
    "-f", "lavfi", "-i", f"sine=frequency=440:duration={DURATION}",
    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-g", "24",
    "-c:a", "aac", "-b:a", "48k", "-shortest",
]

# Files as people have them: no NFO file, names from cameras and downloads.
PLAIN = ("films/Big Buck Bunny (2008).mkv", "films/Sintel.2010.1080p.BluRay.x264.mkv", "films/holiday 2019.mkv",
         "shows/Some Show (2012)/Season 1/Some.Show.S01E01.First.One.1080p.WEB.x264.mkv",
         "shows/Some Show (2012)/Season 1/Some Show 1x02.mkv", "shows/Some Show (2012)/Season 2/S02E01-E02.mkv",
         "shows/Daily News/Daily.News.2019-12-25.mkv")


def _nfo(tag, **fields):
    body = "".join(f"  <{k}>{escape(str(v))}</{k}>\n" for k, v in fields.items())
    return f'<?xml version="1.0" encoding="UTF-8"?>\n<{tag}>\n{body}</{tag}>\n'


def build(root):
    root = Path(root)
    clip = root / "clip.mkv"
    subprocess.run(["ffmpeg", "-v", "error", "-y", *_ENCODE, str(clip)], check=True, timeout=120)
    for title, year in MOVIES:
        name = f"{title} ({year})"
        folder = root / "movies" / name
        folder.mkdir(parents=True)
        os.link(clip, folder / f"{name}.mkv")
        (folder / f"{name}.nfo").write_text(
            _nfo("movie", title=title, year=year, plot=f"Synthetic test clip {title}.", runtime=1),
            encoding="utf-8")
    show = root / "tvshows" / SHOW
    season = show / "Season 01"
    season.mkdir(parents=True)
    (show / "tvshow.nfo").write_text(_nfo("tvshow", title=SHOW, year=2010, plot="Synthetic show."),
                                     encoding="utf-8")
    for s, e, title in EPISODES:
        name = f"{SHOW} S{s:02}E{e:02}"
        os.link(clip, season / f"{name}.mkv")
        (season / f"{name}.nfo").write_text(
            _nfo("episodedetails", title=title, season=s, episode=e, plot="Synthetic episode."),
            encoding="utf-8")
    for name in PLAIN:
        path = root / "plain" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        os.link(clip, path)
    clip.unlink()


def library():
    """Path of the shared read-only library, built once per content of this file."""
    key = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()[:12]
    final = Path(tempfile.gettempdir()) / f"lantern-test-media-{key}"
    if final.is_dir():
        return final
    partial = Path(tempfile.mkdtemp(prefix="lantern-test-media-partial-"))
    try:
        build(partial)
        partial.chmod(0o755)
        try:
            partial.rename(final)
        except OSError:  # a parallel shard finished first
            if not final.is_dir():
                raise
    finally:
        if partial.is_dir():
            shutil.rmtree(partial)
    return final

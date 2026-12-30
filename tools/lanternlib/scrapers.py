"""Makes our two TMDB scrapers from the ones bundled with Kodi. See addons/scrapers/README.md."""

import re
import xml.etree.ElementTree as ET

from .config import ROOT, LanternError

SOURCE = ROOT / "addons" / "scrapers"
# id: (bundled add-on, its entry point, ours, folder of our files, file with the API key, the key's place in it)
SCRAPERS = {
    "metadata.lantern.movies": (
        "metadata.themoviedb.org.python", "python/scraper.py", "python/lantern_movies.py",
        "python/lib/tmdbscraper/tmdbapi.py", r"(?m)^(TMDB_PARAMS = \{'api_key': ')([0-9a-f]{32})('\})$"),
    "metadata.lantern.tvshows": (
        "metadata.tvshows.themoviedb.org.python", "main.py", "lantern_tvshows.py",
        "lib/config.py", r"(?m)^(TMDB_API_KEY = ')([0-9a-f]{32})(')$"),
}


def _once(pattern, new, text, what):
    text, count = re.subn(pattern, new, text)
    if count != 1:
        raise LanternError(f"{what}: found {count} times, expected once. Has Kodi changed its scraper?")
    return text


def _addon_xml(text, ours, theirs, entry, our_entry, name):
    label = f"{name} {ours.rpartition('.')[2]}"
    root = ET.fromstring(text)
    version = root.get("version")
    text = _once(rf'(<addon id="){re.escape(theirs)}"', rf'\g<1>{ours}"', text, f"{theirs} id")
    text = _once(r'(?s)(<addon [^>]*?\bname=")[^"]*"', rf'\g<1>{label}"', text, f"{theirs} name")
    text = _once(r'(?s)(<addon [^>]*?\bprovider-name=")[^"]*"', rf'\g<1>{name}, based on Team Kodi"', text, f"{theirs} provider")
    text = _once(rf'library="{re.escape(entry)}"', f'library="{our_entry}"', text, f"{theirs} entry point")
    note = (f"Modified by {name}, not by Team Kodi. Made from {theirs} {version}: titles without a match are added under their file name.")
    text = _once(r"(?s)<news>.*?</news>", f"<news>{note}</news>", text, f"{theirs} news")
    # Their forum and repository are not the place to report problems with a changed copy.
    text = re.sub(r"[ \t]*<forum>.*?</forum>\n", "", text)
    ET.fromstring(text)
    return text


def build(cfg, read, names):
    """{asset path: bytes} for our scrapers. read(name) returns a bundled asset, names lists them."""
    files, key = {}, cfg.get("tmdb_api_key", "")
    for ours, (theirs, entry, our_entry, key_file, key_pattern) in SCRAPERS.items():
        base = f"addons/{theirs}/"
        copied = {n[len(base):]: n for n in names if n.startswith(base) and "/__pycache__/" not in n}
        if "addon.xml" not in copied:
            continue
        for relative, source in copied.items():
            data = read(source)
            if relative == "addon.xml":
                data = _addon_xml(data.decode("utf-8"), ours, theirs, entry, our_entry, cfg["app"]["name"]).encode("utf-8")
            elif relative == key_file:
                text = data.decode("utf-8")
                # Checked even without a key of our own, so that a change in Kodi shows up now and not at release.
                text = _once(key_pattern, rf"\g<1>{key or chr(92) + 'g<2>'}\g<3>", text, f"{theirs} API key")
                # What TMDB sees. The series scraper sends the add-on's id by itself.
                data = text.replace("Kodi Movie scraper by Team Kodi", ours).encode("utf-8")
            files[f"addons/{ours}/{relative}"] = data
        folder = our_entry.rpartition("/")[0]
        for name in ("lantern_fallback.py", our_entry.rpartition("/")[2]):
            files[f"addons/{ours}/{folder}{'/' if folder else ''}{name}"] = (SOURCE / name).read_bytes()
    return files


def ids(files):
    return [name for name in SCRAPERS if f"addons/{name}/addon.xml" in files]

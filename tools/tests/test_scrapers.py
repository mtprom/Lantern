import pytest

from lanternlib import scrapers
from lanternlib.config import LanternError, load

XML = """<addon id="{id}" name="Theirs" version="1.2" provider-name="Team Kodi">
  <extension point="x" library="{entry}"/>
  <extension point="xbmc.addon.metadata"><news>old
news</news>
    <license>GPL-2.0-or-later</license>
    <forum>https://forum.example</forum>
  </extension>
</addon>
"""
MOVIES, SHOWS = "addons/metadata.themoviedb.org.python/", "addons/metadata.tvshows.themoviedb.org.python/"
THEIR_KEY, OUR_KEY = "ab" * 16, "01" * 16


@pytest.fixture
def base():
    return {
        MOVIES + "addon.xml": XML.format(id=MOVIES.split("/")[1], entry="python/scraper.py"),
        MOVIES + "LICENSE.txt": "GPL",
        MOVIES + "python/lib/tmdbscraper/tmdbapi.py": f"TMDB_PARAMS = {{'api_key': '{THEIR_KEY}'}}\n",
        SHOWS + "addon.xml": XML.format(id=SHOWS.split("/")[1], entry="main.py"),
        SHOWS + "lib/config.py": f"A = 1\nTMDB_API_KEY = '{THEIR_KEY}'\n",
        "addons/other/addon.xml": "",
    }


def build(base, key=""):
    files = scrapers.build({**load(), "tmdb_api_key": key}, lambda name: base[name].encode(), base)
    return {name: data.decode() for name, data in files.items()}


def test_copies_are_ours_and_say_so(base):
    files = build(base)
    assert scrapers.ids(files) == ["metadata.lantern.movies", "metadata.lantern.tvshows"]
    text = files["addons/metadata.lantern.movies/addon.xml"]
    assert 'library="python/lantern_movies.py"' in text and "Modified by Lantern, not by Team Kodi" in text
    assert "<license>GPL-2.0-or-later</license>" in text and "forum" not in text
    assert files["addons/metadata.lantern.movies/LICENSE.txt"] == "GPL"
    assert {"addons/metadata.lantern.movies/python/lantern_fallback.py", "addons/metadata.lantern.tvshows/lantern_fallback.py",
            "addons/metadata.lantern.tvshows/lantern_tvshows.py"} <= set(files)


def test_one_value_replaces_the_key_in_both(base):
    assert sum(THEIR_KEY in text for text in build(base).values()) == 2
    files = build(base, OUR_KEY)
    assert sum(OUR_KEY in text for text in files.values()) == 2 and not any(THEIR_KEY in text for text in files.values())


@pytest.mark.parametrize("name", [MOVIES + "addon.xml", SHOWS + "lib/config.py"])
def test_a_changed_original_stops_the_build(base, name):
    base[name] = "<addon/>"
    with pytest.raises(LanternError, match="Has Kodi changed its scraper"):
        build(base)

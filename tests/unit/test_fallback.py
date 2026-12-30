"""The part of our scrapers that reads episodes from file names."""
import importlib.util
import sys
import types

import pytest
from conftest import ROOT


@pytest.fixture(scope="module")
def fallback():
    names = [n for n in ("xbmcgui", "xbmcvfs") if n not in sys.modules]
    for name in names:
        sys.modules[name] = types.ModuleType(name)
    spec = importlib.util.spec_from_file_location("lantern_fallback", ROOT / "addons/scrapers/lantern_fallback.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for name in names:
        del sys.modules[name]
    return module


@pytest.mark.parametrize("path,expected", [
    ("Show.S01E02.The.Name.1080p.WEB.x264-GRP.mkv", (1, 2, "The Name")),
    ("Season 1/Show - s01e03.mkv", (1, 3, "")),
    ("Show 2x05 - Größe.mkv", (2, 5, "Größe")),
    ("Season 02/Show S02 - E07 [abc].mkv", (2, 7, "")),
    ("Show/ep12.mkv", (1, 12, "")),
    ("Mini Part IV.mkv", (1, 4, "")),
    ("Show 103 Title.mkv", (1, 3, "Title")),
    ("Show S00E01 Special.mkv", (0, 1, "Special")),
])
def test_one_episode(fallback, path, expected):
    assert expected in [(e.season, e.number, e.title) for e in fallback.episodes_in(path)]


def test_several_and_dated_episodes(fallback):
    for name in ("Show S01E01E02E03.mkv", "Show S01E01-E03.mkv", "Show S01E01-03.mkv"):
        assert {(1, 1), (1, 2), (1, 3)} <= {(e.season, e.number) for e in fallback.episodes_in(name)}, name
    assert {(1, 1)} == {(e.season, e.number) for e in fallback.episodes_in("Show S01E01-720p.mkv") if e.season == 1}
    assert (2019, 1225, "2019-12-25") in [(e.season, e.number, e.date) for e in fallback.episodes_in("News.2019-12-25.mkv")]
    assert fallback.episodes_in("holiday.mkv") == []


def test_names_survive_the_id_table(fallback):
    assert fallback.unpack(fallback.pack("A|B", "2010")) == ("A|B", "2010")
    assert fallback.unpack(fallback.pack("A", None)) == ("A", "")
    assert fallback.ids_of("123") == {} == fallback.ids_of("not json")

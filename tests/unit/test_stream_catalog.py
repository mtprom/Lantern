"""Fixtures exercise the same bridge and display model bundled in Lantern."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys
import time
from urllib.parse import parse_qsl, urlsplit
import xml.etree.ElementTree as ET

import pytest

ROOT = Path(__file__).resolve().parents[2]
PLUGIN = ROOT / "addons/plugin.video.lantern"
sys.path.insert(0, str(PLUGIN))
import catalog as model
import lantern_data as data


def test_shelves_and_remote_targets():
    for name, controls in {"Episodes": {63}, "Grid": {62, 63}, "Shelves": {51, 52}, "Details": {61}}.items():
        window = ET.parse(PLUGIN / "resources/skins/default/1080i" / (name + ".xml"))
        ids = {int(c.get("id")) for c in window.iter("control") if c.get("id")}
        assert controls == ids
        assert int(window.findtext("defaultcontrol")) in ids
    home = ET.parse(ROOT / "distro/overlay/addons/skin.estuary/xml/Home.xml")
    feeds = {p.get("value") for p in home.iter("param") if p.get("name") == "feed"}
    assert feeds == set(model.HOME) | {"continue", "next", "watchlist"}


def test_discovery_filters_and_dates():
    path, params = data.discovery("tv", "popular", dict(year=2004, genre=35, language="fr", service=8))
    assert path == "discover/tv"
    assert params["first_air_date_year"] == 2004
    assert params["with_watch_providers"] == 8
    assert params["with_genres"] == 35 and params["with_original_language"] == "fr"
    assert "primary_release_date.gte" in data.discovery("movie", "upcoming", {})[1]
    assert model.matches({"genres": [35], "year": "2004"}, {"genre": 35, "year": 2004})
    assert not model.matches({"genres": [35]}, {"genre": 99})


def test_search_omits_people_and_retains_pagination(monkeypatch):
    def result(path, **query):
        assert path == "search/multi" and query == dict(query="A & B", page=2)
        return {"results": [{"media_type": "person"}, {"media_type": "movie", "id": 12,
                             "title": "A & B", "release_date": "2001-01-01"}], "total_pages": 3}
    monkeypatch.setattr(data, "tmdb", result)
    page = data.catalog(dict(feed="search", term="A & B", page=2, kind="multi"))
    assert page["more"]
    assert [i["title"] for i in page["items"]] == ["A & B"]


def test_episode_routes_and_continue_deduplication():
    show = data.card({"id": 123, "name": "A & B", "first_air_date": "2020-04-03"}, "tv")
    episode = data.episode_card(show, {"name": "¿Why?", "episode_number": 2, "season_number": 4, "runtime": 41})
    assert model.key(episode) == "episode.123.4.2"
    assert model.combine([episode], [episode, show]) == [episode, show]
    for manual, prefetch in [(True, False), (False, False), (False, True)]:
        query = dict(parse_qsl(urlsplit(model.playback(episode, manual, prefetch)).query))
        assert query["select"] == ("0" if manual else "1")
        assert query["action"] == ("lantern_prefetch" if prefetch else "play_Item")
        assert query["tvshowtitle"] == "A & B" and query["season"] == "4"
        assert json.loads(query["meta"])["duration"] == 2460
    assert "A & B" not in model.link(episode)


def test_details_cast_and_trailer(monkeypatch):
    monkeypatch.setattr(data, "metadata", lambda kind, ident: dict(id=ident, title="Movie", runtime=90,
        credits={"cast": [{"name": "Actor"}]}, videos={"results": [
            dict(type="Clip", site="YouTube", key="skip"), dict(type="Trailer", site="YouTube", key="found")]}))
    monkeypatch.setattr(data, "watched", lambda i: True)
    monkeypatch.setattr(data, "attach_resume", lambda items: None)
    movie = data.details({"item": {"kind": "movie", "tmdb": 9}})
    assert movie["watched"] and movie["duration"] == 5400
    assert movie["cast"] == ["Actor"] and movie["trailer"] == "found"


def test_cache_coalesces_workers_isolates_users_and_retries(tmp_path):
    a, b = model.Cache(tmp_path, "a"), model.Cache(tmp_path, "b")
    calls = []
    def load(request):
        calls.append(request)
        time.sleep(.04)
        return ["data"]
    request = dict(command="next")
    with ThreadPoolExecutor(max_workers=3) as threads:
        assert list(threads.map(lambda _: a.fetch(request, load, time.sleep), range(3))) == [["data"]]*3
    assert len(calls) == 1
    b.fetch(request, load, time.sleep)
    assert len(calls) == 2
    b.clear_personal()
    with pytest.raises(TimeoutError):
        b.fetch(request, lambda q: (_ for _ in ()).throw(TimeoutError()), time.sleep)
    assert b.fetch(request, load, time.sleep) == ["data"]


def test_recent_search_reuse_and_clear(tmp_path):
    cache = model.Cache(tmp_path, "local")
    for i in range(16):
        cache.recent("Query %s" % i)
    assert len(cache.recent()) == 12
    assert cache.recent("QUERY 8")[0] == "QUERY 8"
    assert len(cache.recent()) == 12
    assert not cache.recent("")


def test_trakt_progress_falls_back_to_device_on_outage(monkeypatch):
    from types import SimpleNamespace
    calls = []
    def progress(connected):
        calls.append(connected)
        if connected:
            raise RuntimeError()
        return ["saved"]
    monkeypatch.setitem(sys.modules, "resources.lib.modules",
                        SimpleNamespace(trakt=SimpleNamespace(getTraktCredentialsInfo=lambda: True)))
    monkeypatch.setattr(data, "progress", progress)
    assert data.dispatch({"command": "progress"}) == ["saved"]
    assert calls == [True, False]


def test_watchlist_mutation_uses_series_id_for_episodes(monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setitem(sys.modules, "resources.lib.modules",
                        SimpleNamespace(control=SimpleNamespace(setting=lambda k: "false")))
    def request(path, body):
        assert path == "sync/watchlist/remove"
        assert body == {"shows": [{"ids": {"tmdb": 431}}]}
        return {"deleted": {"shows": 1}}
    monkeypatch.setattr(data, "trakt_data", request)
    assert data.watchlist(dict(item={"kind": "episode", "tmdb": 431}, remove=True))


def test_home_refreshes_progress_without_reloading_public_rows(tmp_path):
    cache = model.Cache(tmp_path, "local")
    count = []
    def load(request):
        count.append(request["command"])
        return list(count)
    for played in (False, True):
        stamp = str(time.time_ns()) if played else ""
        cache.fetch({"command": "progress"}, load, time.sleep, played=stamp)
        cache.fetch({"command": "catalog"}, load, time.sleep, played=stamp)
    assert count == ["progress", "catalog", "progress"]


def test_home_card_action_and_branding():
    skin = ROOT / "distro/overlay/addons/skin.estuary/xml"
    home = ET.parse(skin / "Home.xml")
    assert not any(label.text in ("@APP_NAME@", "Lantern") for label in home.iter("label"))
    rows = home.findall(".//include[@content='LnRow']")
    assert [r.find("param[@name='route']").get("value") for r in rows] == ["path"] + ["details"] * 7
    includes = ET.parse(skin / "Includes_Lantern.xml")
    click = includes.findtext(".//include[@name='LnRow']//control[@type='list']/onclick")
    assert click.startswith("RunPlugin(") and "Property($PARAM[route])" in click

def test_resume_by_show_season_and_episode_preserves_local_seconds():
    show = dict(kind="tv", tmdb=131, title="Series", percent=87, resume_seconds=4000, watched=True)
    cards = [data.episode_card(show, dict(season_number=2, episode_number=n)) for n in (1, 2)]
    data.apply_resume(cards, [
        dict(tmdb_id="131", season=2, episode=1, resume_point="37.42", curr_time="720.51"),
        dict(tmdb_id="131", season=1, episode=2, resume_point="42", curr_time="500"),
        dict(tmdb_id="512", season=2, episode=2, resume_point="80", curr_time="800"),
    ], 85)
    assert cards[0]["resume_seconds"] == 720.51
    assert cards[0]["percent"] == 37.42
    assert not {"resume_seconds", "percent", "watched"}.intersection(cards[1])
    play = dict(parse_qsl(urlsplit(model.playback(cards[0])).query))
    assert json.loads(play["meta"])["resume_seconds"] == 720.51


def test_trakt_resume_uses_newest_real_pause_and_skips_finished():
    items = [dict(kind="movie", tmdb=i) for i in (1, 2, 3)]
    data.apply_resume(items, [
        dict(tmdb="1", progress="45.77", paused_at="2026-08-07"),
        dict(tmdb="1", progress="11", paused_at="2026-08-06"),
        dict(tmdb="2", progress=1),
        dict(tmdb="3", progress=98),
    ], 85)
    assert items[0]["percent"] == 45.77
    assert "percent" not in items[1] and "percent" not in items[2]

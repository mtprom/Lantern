"""The cards of Continue Watching, from rows as JSON-RPC gives them."""
import pytest
from lantern import watching

WORDS = {"left": "%d min left", "next": "Next episode", "movie": "Film", "series": "Series"}


def row(season, episode, folder="a", file=None, **more):
    ident = more.pop("episodeid", season * 1000 + episode * 10 + (folder != "a"))
    return {"episodeid": ident, "season": season, "episode": episode, "title": "T%d" % episode, "showtitle": "Show", "playcount": 0,
            "lastplayed": "", "resume": {"position": 0, "total": 0}, "runtime": 1500,
            "file": file or "/%s/Show S%02dE%02d.mkv" % (folder, season, episode), **more}


def seen(day):
    return {"playcount": 1, "lastplayed": "2026-01-%02d 20:00:00" % day}


def stopped(day, position=600):
    return {"lastplayed": "2026-01-%02d 20:00:00" % day, "resume": {"position": position, "total": 1500}}


def card(*rows):
    return watching.series(list(rows), WORDS)


def test_a_film():
    film = {"movieid": 3, "title": "Film", "year": 2010, "file": "/f.mkv", "lastplayed": "2026-01-01 00:00:00", "art": {"poster": "p"},
            "resume": {"position": 1800, "total": 5400}}
    found = watching.film(film, WORDS)
    assert (found.path, found.tag, found.meta, found.left, found.percent, found.art) == ("/f.mkv", "2010", "2010   •   1h 30m", "60 min left", "33", "p")
    assert watching.film(dict(film, resume={"position": 0, "total": 0}), WORDS) is None


def test_the_next_episode_of_the_same_set():
    assert card(row(1, 1, **seen(1)), row(1, 1, "b"), row(1, 2), row(1, 2, "b")).path == "/a/Show S01E02.mkv"
    found = card(row(1, 1), row(1, 1, "b", **seen(1)), row(1, 2), row(1, 2, "b"))
    assert found.path == "/b/Show S01E02.mkv" and found.key == ("episode", 1021) and found.left == "Next episode" and found.percent == "0"


def test_seen_in_one_copy_is_seen():
    rows = [row(1, 1, **seen(1)), row(1, 1, "b"), row(1, 2), row(1, 2, "b", **seen(2)), row(1, 3), row(1, 3, "b")]
    assert card(*rows).path == "/b/Show S01E03.mkv"
    assert card(row(1, 1, **seen(1)), row(1, 1, "b")) is None


def test_the_copy_that_was_stopped():
    found = card(row(1, 1, **seen(3)), row(1, 1, "b"), row(1, 2), row(1, 2, "b", **stopped(4)))
    assert found.path == "/b/Show S01E02.mkv" and found.left == "15 min left" and found.percent == "40"
    # also if another episode was watched after it
    assert card(row(1, 1, **seen(5)), row(1, 2), row(1, 2, "b", **stopped(4))).path == "/b/Show S01E02.mkv"
    # but not if it was finished from another copy since
    assert card(row(1, 2, **seen(5)), row(1, 2, "b", **stopped(4)), row(1, 3)).tag == "S1 E3"


def test_two_episodes_in_one_file():
    both = {"file": "/a/Show S01E01E02.mkv"}
    assert card(row(1, 1, **both, **seen(1)), row(1, 2, **both, **seen(1)), row(1, 3)).tag == "S1 E3"
    assert card(row(1, 1, **both, **stopped(1)), row(1, 2, **both, **stopped(1)), row(1, 3)).tag == "S1 E1"


def test_a_whole_season_marked_in_the_same_second():
    assert card(*[row(1, n, **seen(1)) for n in range(1, 9)], row(2, 1), row(2, 2)).tag == "S2 E1"


def test_specials():
    assert card(row(0, 1), row(1, 1, **seen(1)), row(1, 2)).tag == "S1 E2"
    assert card(row(0, 1), row(1, 1, **seen(1))) is None  # not offered after the end
    after = card(row(0, 1, **seen(2)), row(0, 2), row(1, 1, **seen(1)), row(1, 2))
    assert after.tag == "S1 E2" and after.date.startswith("2026-01-02")
    assert card(row(0, 1, **seen(2)), row(0, 2), row(1, 1)).tag == "S0 E2"
    assert card(row(0, 1, **stopped(2)), row(1, 1, **seen(1)), row(1, 2)).tag == "S0 E1"


@pytest.mark.parametrize("rows", [[], [row(1, 1)], [row(1, 1, lastplayed="2026-01-01 00:00:00")]])
def test_nothing_to_go_on_with(rows):
    assert card(*rows) is None


def show(ident, title="Show", watched=0, total=10, played="", year=2010, **ids):
    return {"tvshowid": ident, "title": title, "year": year, "uniqueid": ids, "watchedepisodes": watched, "episode": total, "lastplayed": played}


def test_entries_of_one_series_go_together():
    assert watching.groups([show(1, watched=1, played="2", tmdb="5", tvdb="6"), show(2, "Other name", tmdb="5")]) == [[1, 2]]
    assert watching.groups([show(1, watched=1, played="2"), show(2, "SHOW")]) == [[1, 2]]
    assert watching.groups([show(1, watched=1, played="2", tmdb="5"), show(2, tmdb="7")]) == [[1]]
    assert watching.groups([show(1, watched=1, played="2"), show(2, year=1978)]) == [[1]]


def test_a_finished_entry_whose_other_half_goes_on():
    """Kodi calls neither of the two "in progress"."""
    assert watching.groups([show(1, watched=1, total=1, played="2"), show(2, total=8)]) == [[1, 2]]
    assert watching.groups([show(1, watched=3, total=3, played="2"), show(2, "Untouched")]) == []


def test_order_and_number():
    shows = [show(n, "S%d" % n, watched=1, played="2026-01-%02d" % n) for n in range(1, 29)]
    assert watching.groups(shows)[0] == [28]
    read = []

    def rows():
        for n in range(28, 0, -1):
            read.append(n)
            yield [row(1, 1, **seen(n)), row(1, 2)]
    film = {"movieid": 1, "title": "F", "file": "/f", "lastplayed": "2026-01-28 10:00:00", "resume": {"position": 5, "total": 50}}
    found = watching.cards([film], rows(), WORDS)
    assert len(found) == 12 == len(read) and [c.kind for c in found[:3]] == ["Series", "Film", "Series"]


def test_strings_for_the_skin():
    out = watching.strings([card(row(1, 1, **stopped(1)))])
    assert len(out) == 96 and out["cw.1.title"] == "Show" and out["cw.1.tag"] == "S1 E1" and out["cw.2.path"] == ""

"""The home screen with a remote: menu, rows, removing a title from Continue Watching, searching."""
import time

import pytest

from harness.screen import react, wait_dialog, wait_mode
from harness.util import wait_until

pytestmark = pytest.mark.addon


@pytest.fixture
def kodi(make_kodi, servers):
    """On the home screen, with films and a series added while Kodi was running."""
    server, kodi = servers("http"), make_kodi()
    kodi.drop_in_inbox({"version": 1, "sources": [
        {"name": "Movies", "url": server.url("movies/"), "content": "movies"},
        {"name": "TV", "url": server.url("tvshows/"), "content": "tvshows"}]})
    kodi.start()
    wait_mode(kodi, "ready")
    react(kodi, "BackSpace")
    wait_dialog(kodi, "Home")
    wait_until(lambda: count(kodi, 51) and count(kodi, 52), 20, "both rows, which were empty when Kodi started")
    return kodi


def count(kodi, row):
    return int(kodi.label(f"Container({row}).NumItems") or 0)


def focus(kodi):
    return int(kodi.label("System.CurrentControlID") or 0)


def stopped(kodi):
    """Two films stopped half way, the later one first in the row. Their titles, in that order."""
    films = kodi.rpc("VideoLibrary.GetMovies")["movies"][:2]
    for hour, film in enumerate(films):
        kodi.rpc("VideoLibrary.SetMovieDetails", movieid=film["movieid"], lastplayed=f"2026-01-01 2{hour}:00:00",
                 resume={"position": 600, "total": 5400})
    titles = [film["label"] for film in reversed(films)]
    wait_until(lambda: row(kodi) == titles, 15, "Continue Watching")
    return titles


def row(kodi):
    return [t for t in (kodi.label(f"Skin.String(cw.{n}.title)") for n in (1, 2, 3)) if t]


def test_every_place_can_be_reached(kodi):
    seen = [focus(kodi)]
    for key in ("Down", "Down", "Up", "Up", "Up", *["Right"] * 6, "Right"):
        kodi.press(key)
        seen.append(focus(kodi))
    assert seen == [11, 51, 52, 51, 11, 22, 23, 24, 29, 25, 26, 27, 29]
    assert not kodi.python_errors()


def test_removing_titles(kodi):
    first, second = stopped(kodi)
    wait_until(lambda: kodi.label("Window(home).Property(row)") == "50", 5, "Continue Watching to be selected")
    assert focus(kodi) == 11
    kodi.press("Right")
    assert focus(kodi) == 12
    kodi.press("Return")
    wait_until(lambda: row(kodi) == [second], 5, "one title less")
    kodi.press("Down")
    wait_until(lambda: kodi.label("Container(50).ListItem.Label") == second, 5, "the other card")  # Kodi updates cards once a second
    kodi.press("c")
    wait_dialog(kodi, "Context menu")
    react(kodi, "Return")
    wait_until(lambda: row(kodi) == [], 5, "an empty row")
    wait_until(lambda: focus(kodi) in (11, 51), 5, "the focus on something")
    films = {film["label"]: film for film in kodi.rpc("VideoLibrary.GetMovies", properties=["resume"])["movies"]}
    assert len(films) == 3 and films[first]["resume"]["position"] == films[second]["resume"]["position"] == 600
    # Played again, it is back
    kodi.rpc("VideoLibrary.SetMovieDetails", movieid=films[first]["movieid"], lastplayed="2026-01-02 20:00:00")
    wait_until(lambda: row(kodi) == [first], 15, "the title again")
    assert not kodi.python_errors()


def test_a_first_card_scrolls_the_list_with_it(kodi):
    kodi.press("Down", "Down")
    assert focus(kodi) == 52
    stopped(kodi)
    time.sleep(1)
    assert focus(kodi) == 52 and kodi.label("Window(home).Property(row)") == "52"
    kodi.press("Up", "Up")
    assert focus(kodi) == 50


def test_the_menu_of_other_rows_is_kodis_own(kodi):
    kodi.press("Down", "c")
    wait_dialog(kodi, "Context menu")
    kodi.press("Escape")
    assert focus(kodi) == 51


def test_searching(kodi):
    title = kodi.rpc("VideoLibrary.GetMovies")["movies"][0]["label"]
    kodi.press("Up", *["Right"] * 4)
    assert focus(kodi) == 25
    react(kodi, "Return")
    wait_dialog(kodi, "Virtual keyboard")
    kodi.rpc("Input.SendText", text=title, done=True)
    wait_dialog(kodi, "Videos")
    wait_until(lambda: kodi.label("Container.NumItems") == "1", 10, "one film")
    assert not kodi.python_errors()

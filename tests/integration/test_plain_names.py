"""Files without NFO files: they are in the library with and without a film database."""
import pytest

from harness.profiles import profile
from harness.screen import react, setup_screen, wait_mode
from harness.util import wait_until

pytestmark = pytest.mark.addon
FILMS = {("Big Buck Bunny", 2008), ("Sintel", 2010), ("holiday", 2019)}
EPISODES = {("Some Show", 1, 1): "First One", ("Some Show", 1, 2): "Episode 2", ("Some Show", 2, 1): "Episode 1",
            ("Some Show", 2, 2): "Episode 2", ("Daily News", 2019, 1225): "Episode 1225"}
BOTH = (("plain/films/", "movies"), ("plain/shows/", "tvshows"))


def films(kodi):
    return {(m["title"], m["year"]): m for m in kodi.rpc(
        "VideoLibrary.GetMovies", properties=["title", "year", "uniqueid", "plot", "playcount"]).get("movies", [])}


def episodes(kodi):
    return {(e["showtitle"], e["season"], e["episode"]): e["title"] for e in kodi.rpc(
        "VideoLibrary.GetEpisodes", properties=["title", "showtitle", "season", "episode"]).get("episodes", [])}


def said(kodi, words, timeout=30):
    return wait_until(lambda: words in setup_screen(kodi)["text"] and setup_screen(kodi), timeout, f"the TV to say {words!r}")


@pytest.mark.parametrize("protocol", ["http", "smb"])
def test_plain_names_without_internet(make_kodi, servers, protocol):
    server = servers(protocol, open=True)
    kodi = make_kodi()
    kodi.drop_in_inbox(profile(server, *BOTH))
    kodi.start()
    wait_mode(kodi, "ready")
    said(kodi, "Everything is added. Titles: 8", 45)
    assert set(films(kodi)) == FILMS
    assert episodes(kodi) == EPISODES
    assert all(list(m["uniqueid"]) == ["lantern.pending"] for m in films(kodi).values())
    assert not kodi.condition("System.HasActiveModalDialog")
    react(kodi, "Return")
    kodi.assert_playing()


def test_match_when_the_database_answers(make_kodi, servers, film_database):
    kodi = make_kodi()
    database = film_database(kodi)
    kodi.drop_in_inbox(profile(servers("http"), *BOTH))
    kodi.start()
    said(kodi, "Everything is added. Titles: 8", 60)
    found = films(kodi)
    assert set(found) == FILMS
    assert found["Sintel", 2010]["plot"] == "From the test database." and found["Sintel", 2010]["uniqueid"]["tmdb"] == "45745"
    assert list(found["holiday", 2019]["uniqueid"]) == ["lantern.unmatched"]
    # The database knows one episode of the show. The others are there under the names of their files.
    assert episodes(kodi) == {**EPISODES, ("Some Show", 1, 1): "The Real Name"}
    assert all(query["api_key"] for _, query in database.requests)


def test_titles_added_offline_are_matched_after_a_later_start(make_kodi, servers, film_database):
    kodi = make_kodi()
    kodi.drop_in_inbox(profile(servers("http"), *BOTH))
    kodi.start()
    said(kodi, "Everything is added. Titles: 8", 45)
    before = films(kodi)
    assert list(before["Sintel", 2010]["uniqueid"]) == ["lantern.pending"]
    kodi.rpc("VideoLibrary.SetMovieDetails", movieid=before["Sintel", 2010]["movieid"], playcount=3)
    kodi.quit()
    film_database(kodi)
    kodi.start()
    wait_until(lambda: "tmdb" in films(kodi).get(("Sintel", 2010), {}).get("uniqueid", {}), 45, "the film to be matched")
    wait_until(lambda: episodes(kodi).get(("Some Show", 1, 1)) == "The Real Name", 30, "the show to be matched")
    wait_until(lambda: list(films(kodi)["holiday", 2019]["uniqueid"]) == ["lantern.unmatched"], 30, "the rest to be looked up")
    assert films(kodi)["Sintel", 2010]["playcount"] == 3, "what was watched is kept"
    assert set(films(kodi)) == FILMS
    wait_until(lambda: set(episodes(kodi)) == set(EPISODES), 20, "all episodes")


def test_the_screen_admits_what_is_missing(make_kodi, servers):
    """Music videos have no scraper that knows file names, so Kodi leaves them out."""
    kodi = make_kodi()
    server = servers("http")
    kodi.drop_in_inbox(profile(server, ("plain/films/", "musicvideos")))
    kodi.start()
    said(kodi, "None of the 3 files were recognised", 45)
    react(kodi, "Down", "Return")  # Browse files
    wait_until(lambda: kodi.window()["label"] == "Videos", 10, "the list of files")
    wait_until(lambda: kodi.label("Container.FolderPath") == server.url("plain/films/"), 10, "the added folder")
    assert int(kodi.label("Container.NumItems")) >= 3

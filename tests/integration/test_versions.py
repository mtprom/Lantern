"""Several copies of a title: which one plays, which one is resumed, and what Continue Watching offers next."""
import subprocess

import pytest

from harness.util import wait_until

pytestmark = pytest.mark.addon
LENGTH = 1200  # seconds: Kodi keeps no position in the first three minutes
SRT = "1\n00:00:00,000 --> 00:19:00,000\nHello\n"
FILM = "Sintel"  # harness/tmdb.py knows it
POOR, PLAIN, BEST = (f"films/{folder}/{FILM} (2010)/{FILM} (2010) {name}.mkv" for folder, name in (
    ("one", "720p WEB"), ("two", "1080p BluRay"), ("three", "1080p WEB")))
SETS = {"A": "series/first/Signal Hill/Season 1/Signal.Hill.S01E%02d.1080p.WEB.x264-AAA.mkv",
        "B": "series/second/Signal Hill/Season 1/Signal.Hill.S01E%02d.720p.HDTV.x264-BBB.mkv"}


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    """Pictures of one colour at two a second: quick to make, and as large as they say. Without NFO files, because Kodi does not
    group films that have them (CVideoInfoScanner::RetrieveInfoForMovie)."""
    root = tmp_path_factory.mktemp("copies")
    (root / "a.srt").write_text(SRT)

    def clip(name, size, *languages):
        inputs = [x for _ in languages for x in ("-i", root / "a.srt")]
        maps = [x for n in range(len(languages) + 1) for x in ("-map", str(n))]
        tags = [x for n, lang in enumerate(languages) for x in (f"-metadata:s:s:{n}", f"language={lang}")]
        subprocess.run(["nice", "ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c=0x2a2040:size={size}:rate=2:duration={LENGTH}",
                        *inputs, *maps, *tags, "-c:v", "libx264", "-preset", "ultrafast", "-g", "20", root / name], check=True, timeout=80)
        return root / name

    def place(clip, path):
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.hardlink_to(clip)

    small, large = clip("720.mkv", "1280x720"), clip("1080.mkv", "1920x1080")
    for source, path in ((small, POOR), (large, PLAIN), (clip("sub.mkv", "1920x1080", "ger", "eng"), BEST)):
        place(source, path)
    for source, name in ((large, "A"), (small, "B")):
        for number in (1, 2, 3):
            place(source, SETS[name] % number)
    return root


@pytest.fixture
def kodi(make_kodi, media, film_database):
    """A Kodi with all of it in its library, on the home screen."""
    kodi = make_kodi()
    film_database(kodi)  # Kodi groups films by the number this gives them
    folders = [(f"films/{n}/", "movies") for n in ("one", "two", "three")] + [(f"series/{n}/", "tvshows") for n in ("first", "second")]
    entries = "".join(f'<source><name>{folder}</name><path pathversion="1">{media}/{folder}</path></source>' for folder, _ in folders)
    (kodi.data / "userdata" / "sources.xml").write_text(f"<sources><video>{entries}</video></sources>")
    kodi.start()
    for folder, content in folders:
        kodi.rpc("VideoLibrary.SetSourceContent", path=f"{media}/{folder}", content=content, scraperid=f"metadata.lantern.{content}", refresh=True)
    wait_until(lambda: len(kodi.episodes()) == 6 and kodi.movies() and not kodi.condition("Library.IsScanningVideo"), 45, "the library")
    return kodi


def default_copy(kodi):
    films = kodi.movies()
    assert len(films) == 1
    return films[0]["file"]


def playing(kodi):
    if not kodi.playback_seconds():
        return None
    return kodi.rpc("Player.GetItem", playerid=1, properties=["file"])["item"]["file"]


def open_copy(kodi, item, path):
    kodi.rpc("Player.Open", item=item)
    wait_until(lambda: playing(kodi) == str(path), 20, f"{path} to play")


def stop_at(kodi, percent):
    kodi.rpc("Player.Seek", playerid=1, value={"percentage": percent})
    wait_until(lambda: (kodi.playback_seconds() or 0) >= LENGTH * percent / 100 - 15, 20, "the seek")
    kodi.rpc("Player.Stop", playerid=1)
    wait_until(lambda: not kodi.rpc("Player.GetActivePlayers"), 10, "the player to stop")


def first_card(kodi, path, timeout=15):
    wait_until(lambda: kodi.label("Skin.String(cw.1.path)") == str(path), timeout, f"{path} in Continue Watching")


def press_play(kodi, control=11):
    """On the button of the home screen, or on the row itself."""
    kodi.rpc("GUI.ActivateWindow", window="home")
    wait_until(lambda: kodi.condition("Window.IsActive(home) + [Control.HasFocus(11) | Control.HasFocus(50)]"), 10, "the home screen")
    if not kodi.condition("Control.HasFocus(11)"):
        kodi.press("BackSpace")
    wait_until(lambda: kodi.condition("Control.HasFocus(11)"), 10, "the focus on the button")
    if control == 50:
        kodi.press("Down")
        wait_until(lambda: kodi.condition("Control.HasFocus(50)"), 10, "the focus on the row")
    kodi.press("Return")


def test_film_in_three_copies(kodi, media):
    poor, best = str(media / POOR), str(media / BEST)
    wait_until(lambda: default_copy(kodi) == best, 30, "the copy in 1080p with English subtitles to be the default")
    film = {"movieid": kodi.movies()[0]["movieid"]}
    assert kodi.rpc("Settings.GetSettingValue", setting="videolibrary.newversionsaredefault")["value"] is False
    open_copy(kodi, film, best)
    stop_at(kodi, 50)
    first_card(kodi, best)
    press_play(kodi, 50)
    wait_until(lambda: playing(kodi) == best and kodi.playback_seconds() > LENGTH / 2 - 60, 20, "the film to go on")

    # Another copy, started by hand from its file.
    kodi.rpc("Player.Stop", playerid=1)
    open_copy(kodi, {"file": poor}, poor)
    stop_at(kodi, 30)
    first_card(kodi, poor)
    assert default_copy(kodi) == poor
    press_play(kodi)
    wait_until(lambda: playing(kodi) == poor and LENGTH * 0.3 - 60 < kodi.playback_seconds() < LENGTH * 0.4, 20, "the other copy to go on")


def test_episode_in_two_sets(kodi, media):
    second = str(media / SETS["B"])
    first = next(e for e in kodi.episodes() if e["file"] == second % 1)
    open_copy(kodi, {"episodeid": first["episodeid"]}, second % 1)
    stop_at(kodi, 95)
    first_card(kodi, second % 2)
    assert kodi.label("Skin.String(cw.1.tag)") == "S1 E2" and kodi.label("Skin.String(cw.1.percent)") == "0"
    press_play(kodi, 50)
    wait_until(lambda: playing(kodi) == second % 2, 20, "the second episode of the same set")
    stop_at(kodi, 40)
    wait_until(lambda: kodi.label("Skin.String(cw.1.percent)") == "40", 15, "the position on the card")
    assert kodi.label("Skin.String(cw.1.path)") == second % 2

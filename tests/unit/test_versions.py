"""Which copy of a title is preferred, and which copy of the next episode belongs with the last one."""
import pytest
from lantern import versions
from lantern.versions import CONFIRMED, HINTED, UNKNOWN, Copy

HD, FHD, UHD = (1280, 720), (1920, 1080), (3840, 2160)


def names(*files):
    return versions.names([("" if "/" in f else "/m/") + f for f in files])


@pytest.mark.parametrize("path,expected", [
    ("/m/Film (2010)/Film.2010.mkv", ("/m/Film (2010)", "Film.2010")),
    ("http://nas/f%c3%bcr/A%20Film.mkv", ("http://nas/für", "A Film")),
    ("davs://nas:5006/a%23b/c%25d.mp4", ("davs://nas:5006/a#b", "c%d")),
    ("smb://nas/100%25/a%20b.mkv", ("smb://nas/100%25", "a%20b")),  # smb names are plain
    ("stack:///m/a,,b cd1.avi , /m/a,,b cd2.avi", ("/m", "a,b cd1")),
    ("stack://http://nas/a%20cd1.avi , http://nas/a%20cd2.avi", ("http://nas", "a cd1")),
    ("bluray://udf%3a%2f%2fsmb%253a%252f%252fnas%252fFilm%25201080p.iso%2f/BDMV/PLAYLIST/00800.mpls", ("smb://nas", "Film 1080p")),
    ("bluray://smb%3a%2f%2fnas%2fFilm.2010.1080p%2f/BDMV/PLAYLIST/00800.mpls", ("smb://nas", "Film.2010.1080p")),
    ("/m/Film 2010/VIDEO_TS/VIDEO_TS.IFO", ("/m", "Film 2010")),
])
def test_names_of_all_kinds_of_addresses(path, expected):
    assert versions.split(path) == expected


@pytest.mark.parametrize("copy,expected", [
    (Copy("/a.mkv", *FHD), "1080"), (Copy("/a.mkv", 1920, 800), "1080"), (Copy("/a.mkv", 1440, 1080), "1080"), (Copy("/a.mkv", *HD), "720"),
    (Copy("/a.mkv", *UHD), "2160"), (Copy("/a.mkv", 1024, 576), "sd"), (Copy("/a.1080p.mkv", *HD), "720"),
    (Copy("/Film.1080p.WEB.mkv"), "1080"), (Copy("/Film 4K.mkv"), "2160"), (Copy("/Film.mkv"), None), (Copy("/x/Film [720p]/film.mkv"), "720"),
    (Copy("/1080p films/Film 720p.mkv"), "720"),
])
def test_resolution(copy, expected):
    assert versions.resolution(copy) == expected


@pytest.mark.parametrize("copy,expected", [
    (Copy("/a.mkv", languages=["ger", "eng"]), CONFIRMED), (Copy("/a.mkv", languages=["en-US"]), CONFIRMED),
    (Copy("/a.mkv", languages=["ger"]), UNKNOWN), (Copy("/a.mkv", languages=[]), UNKNOWN), (Copy("/a.mkv"), UNKNOWN),
    (Copy("/a.mkv", sidecars=["/a.en.srt"]), CONFIRMED), (Copy("/a.mkv", sidecars=["/a.English.sdh.srt"]), CONFIRMED),
    (Copy("/a.mkv", sidecars=["/a.en.forced.srt"]), UNKNOWN), (Copy("/a.mkv", sidecars=["/a.de.srt"]), UNKNOWN),
    (Copy("/a.mkv", sidecars=["/a.srt"]), HINTED), (Copy("/Film.ESub.mkv"), HINTED), (Copy("/Film.Eng.Subs.mkv"), HINTED),
    (Copy("/Film subs english.mkv"), HINTED), (Copy("/Film.MSubs.mkv"), HINTED), (Copy("/The Substitute.mkv"), UNKNOWN),
    (Copy("/Submarine.English.mkv"), UNKNOWN), (Copy("http://n/a%20b.mkv", sidecars=["http://n/a%20b.eng.srt"]), CONFIRMED),
])
def test_english_subtitles(copy, expected):
    assert versions.english_subtitles(copy) == expected


def test_subtitles_belong_to_the_closest_name():
    folder = names("Film.mkv", "Film 1080p.mkv", "Film 1080p.en.srt", "FILM.srt", "Filmed.srt", "Film.nfo")
    assert versions.own_subtitles("/m/Film.mkv", folder) == ["/m/FILM.srt"]
    assert versions.own_subtitles("/m/Film 1080p.mkv", folder) == ["/m/Film 1080p.en.srt"]
    web = names("http://n/a%20b.mkv", "http://n/a%20b.eng.srt")
    assert versions.own_subtitles("http://n/a%20b.mkv", web) == ["http://n/a%20b.eng.srt"]


def test_the_order():
    ranked = [Copy("/f1.mkv", *FHD, ["eng"]), Copy("/f2.ESub.mkv", *FHD, ["ger"]), Copy("/f3.mkv", *FHD, []), Copy("/h1.mkv", *HD, ["eng"]),
              Copy("/h2.mkv", *HD, []), Copy("/u.mkv", *UHD, ["eng"]), Copy("/unknown.mkv"), Copy("/s.mkv", 720, 576, ["eng"])]
    for n in range(len(ranked)):
        assert versions.best(list(reversed(ranked[n:]))) == ranked[n]


def test_between_equals_the_current_one_stays():
    copies = [Copy("/a.mkv", *FHD), Copy("/b.mkv", *FHD)]
    assert versions.best(copies, "/b.mkv").path == "/b.mkv" and versions.best(copies).path == "/a.mkv"


A, B = "Show.S01E0%d.%s1080p.WEB.x264-AAA.mkv", "Show.S01E0%d.%s720p.HDTV.x264-BBB.mkv"


@pytest.mark.parametrize("played,options,expected", [
    # one folder, two sets
    ("/tv/" + B % (1, "Pilot."), ["/tv/" + A % (2, "The.Cat."), "/tv/" + B % (2, "The.Cat.")], 1),
    ("/tv/" + A % (1, "Pilot."), ["/tv/" + A % (2, "The.Cat."), "/tv/" + B % (2, "The.Cat.")], 0),
    # a corrected release is of the same set
    ("/tv/" + B % (1, ""), ["/tv/" + A % (2, ""), "/tv/Show.S01E02.PROPER.720p.HDTV.x264-BBB.mkv"], 1),
    ("/tv/" + B % (1, ""), ["/tv/" + A % (2, ""), "/tv/Show.S01E02.720p.HDTV.REPACK.x264-BBB.mkv"], 1),
    # a folder for every episode
    ("/tv/%s/x.mkv" % (B % (1, ""))[:-4], ["/tv/%s/y.mkv" % (A % (2, ""))[:-4], "/tv/%s/z.mkv" % (B % (2, ""))[:-4]], 1),
    # names say nothing, folders do
    ("/setB/Show/Season 1/S01E01.mkv", ["/setA/Show/Season 1/S01E02.mkv", "/setB/Show/Season 1/S01E02.mkv"], 1),
    ("/setB/Show/Season 1/S01E09.mkv", ["/setA/Show/Season 2/S02E01.mkv", "/setB/Show/Season 2/S02E01.mkv"], 1),
    ("/tv/Show.S01.720p.BluRay-B/S01E09.mkv", ["/tv/Show.S02.1080p.WEB-A/S02E01.mkv", "/tv/Show.S02.720p.BluRay-B/S02E01.mkv"], 1),
    ("http://nas/set%20b/Show/1x01.mkv", ["http://nas/set%20a/Show/1x02.mkv", "http://nas/set%20b/Show/1x02.mkv"], 1),
    # checksums and a group in front
    ("/a/[Bbb] Show - S01E01 [1080p][AB12CD34].mkv", ["/a/[Aaa] Show - S01E02 [1080p][00000000].mkv", "/a/[Bbb] Show - S01E02 [1080p][12345678].mkv"], 1),
    # the set ends here: the closest name
    ("/tv/Show S01E01 720p HDTV.mkv", ["/tv/Show S01E02 1080p WEB.mkv", "/tv/Show S01E02 720p WEB.mkv"], 1),
    # nothing tells them apart but quality
    ("/tv/Show S01E01.mkv", ["/a/Show S01E02 720p.mkv", "/b/Show S01E02 1080p.mkv"], 1),
])
def test_the_next_episode_comes_from_the_same_set(played, options, expected):
    for order in (options, options[::-1]):
        assert versions.following(played, [Copy(p) for p in order]).path == options[expected]


def test_only_copies_that_are_equally_close_are_looked_at():
    looked = []

    def look(copy):
        looked.append(copy.path)
        return copy._replace(width=1920, height=1080) if "b" in copy.path else copy._replace(width=1280, height=720)
    assert versions.following("/tv/x S01E01.mkv", [Copy("/a/x S01E02.mkv"), Copy("/b/x S01E02.mkv")], look).path == "/b/x S01E02.mkv"
    assert len(looked) == 2
    versions.following("/b/x S01E01.mkv", [Copy("/a/x S01E02.mkv"), Copy("/b/x S01E02.mkv")], look)
    assert len(looked) == 2

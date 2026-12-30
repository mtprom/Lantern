from lantern import media

ROOT = "smb://nas/media/"


def tree(paths):
    """A lister over a list of file paths."""
    def lister(url):
        assert url.startswith(ROOT)
        base = url[len(ROOT):]
        dirs, files = [], []
        for path in paths:
            if path.startswith(base):
                head, sep, _ = path[len(base):].partition("/")
                if head and head not in (dirs if sep else files):
                    (dirs if sep else files).append(head)
        return dirs, files
    return lister


def split(paths, url=ROOT):
    lister = tree(paths)
    return media.split_mixed(lister, url, lister(url))


def test_named_folders():
    assert split(["Movies/a.mkv", "TV Shows/x/y.mkv", "Music/a.mp3", "Photos/a.jpg"]) == [
        (ROOT + "Movies/", "movies"), (ROOT + "Music/", "music"), (ROOT + "TV Shows/", "tvshows")]


def test_unnamed_folder_next_to_named_ones_is_looked_into():
    assert (ROOT + "Kids/", "tvshows") in split(["Movies/a.mkv", "Kids/Pingu/Season 1/Pingu S01E01.mkv"])


def test_folder_of_films_and_of_shows_bind_the_root():
    assert split(["Big Buck Bunny (2008)/bbb.mkv", "Sintel (2010)/sintel.mkv"]) == [(ROOT, "movies")]
    assert split(["Show A/Season 1/S01E01.mkv", "Show B/Season 1/1x02.mkv"]) == [(ROOT, "tvshows")]
    assert split(["film.mkv"]) == [(ROOT, "movies")]
    assert split([]) == [(ROOT, "movies")]


def test_loose_films_beside_a_show_folder():
    assert split(["film.mkv", "Series/x.S01E01.mkv"]) == [(ROOT, "movies"), (ROOT + "Series/", "tvshows")]


def test_name_of_the_share_decides():
    url = ROOT + "Films/"
    assert split(["Films/x/S01E01.mkv"], url) == [(url, "movies")]


def test_words():
    assert media.by_name("Music Videos") == "musicvideos"
    assert media.by_name("tv") == "tvshows"
    assert media.by_name("Moviestar backups") is None


def test_first_video_is_natural_order_and_skips_samples():
    lister = tree(["b/Film 10.mkv", "b/Film 2.mkv", "a/sample.mkv", "a/notes.txt", "Trailers/x-trailer.mkv", ".hidden/a.mkv"])
    assert media.first_video(lister, [ROOT]) == ROOT + "b/Film 2.mkv"
    assert media.first_video(tree(["a.txt"]), [ROOT]) is None


def test_first_video_survives_a_folder_that_fails():
    inner = tree(["a/x.mkv", "b/y.mkv"])

    def lister(url):
        if url.endswith("/a/"):
            raise OSError
        return inner(url)
    assert media.first_video(lister, [ROOT]) == ROOT + "b/y.mkv"


def test_encoding_of_children():
    assert media.child("dav://h/", "a b") == "dav://h/a%20b/"
    assert media.child("dav://h/", "a%20b", False) == "dav://h/a%20b"
    assert media.child("smb://h/s/", "a b") == "smb://h/s/a b/"
    assert media.title_of("dav://h/a%20b/") == "a b"


def test_all_videos():
    lister = tree(["a.mkv", "a.nfo", "x/b.mkv", "x/sample.mkv", "Trailers/t.mkv", "disc/BDMV/STREAM/1.m2ts", ".trash/c.mkv"])
    files, complete = media.videos(lister, [ROOT, ROOT + "x/"])
    assert sorted(files) == [ROOT + "a.mkv", ROOT + "x/b.mkv"] and complete
    assert media.videos(lister, [ROOT], folders=0) == ([], False)


def test_same_address():
    assert media.same("dav://h/F%c3%bcr%20a/") == media.same("dav://h/F%C3%BCr a/")

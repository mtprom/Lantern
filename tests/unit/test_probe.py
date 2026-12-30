"""The Matroska reader, on files made by ffmpeg and on broken ones."""
import random
import shutil
import subprocess

import pytest
from lantern import probe

SRT = "1\n00:00:00,000 --> 00:00:01,000\nHello\n"


@pytest.fixture(scope="module")
def make(tmp_path_factory):
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg is not installed")
    folder = tmp_path_factory.mktemp("clips")
    (folder / "a.srt").write_text(SRT)

    def run(name, size, languages=(), *options):
        inputs = [x for _ in languages for x in ("-i", str(folder / "a.srt"))]
        maps = [x for n in range(len(languages) + 1) for x in ("-map", str(n))]
        tags = [x for n, lang in enumerate(languages) for x in ("-metadata:s:s:%d" % n, "language=" + lang)]
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=size=%s:rate=2:duration=2" % size, *inputs, *maps, *tags,
                        "-c:v", "libx264", "-preset", "ultrafast", *options, str(folder / name)], check=True, timeout=60)
        return (folder / name).read_bytes()
    return run


def read(data):
    return probe.matroska(lambda offset, size: data[offset:offset + size])


@pytest.mark.parametrize("size,languages", [("1920x1080", ["eng", "ger"]), ("1280x720", ["ger"]), ("1920x800", [])])
def test_files_of_ffmpeg(make, size, languages):
    assert read(make("a.mkv", size, languages)) == (*map(int, size.split("x")), languages)


def test_forced_subtitles_do_not_count(make):
    assert read(make("f.mkv", "320x180", ["eng", "ger"], "-disposition:s:0", "forced")) == (320, 180, ["ger"])


def test_webm_and_live_files(make):
    assert read(make("w.webm", "320x180", (), "-c:v", "libvpx", "-deadline", "realtime")) == (320, 180, [])
    assert read(make("l.mkv", "320x180", ["eng"], "-live", "1")) == (320, 180, ["eng"])


def test_other_files(make):
    assert read(make("a.mp4", "320x180")) is None
    assert read(b"") is None and read(b"RIFF....AVI ") is None and read(b"\x1a\x45\xdf\xa3") is None


def test_broken_files_never_raise_or_read_on_forever(make):
    good, chance = make("b.mkv", "320x180", ["eng"]), random.Random(1)
    head = good[:2000]
    for cut in range(0, len(head), 7):
        read(head[:cut])
    for _ in range(3000):
        broken = bytearray(head)
        for _ in range(chance.randint(1, 6)):
            broken[chance.randrange(4, len(broken))] = chance.randrange(256)
        requests = []

        def source(offset, size):
            requests.append(size)
            return bytes(broken[offset:offset + size])
        found = probe.matroska(source)
        assert found is None or found[0] < 2 ** 64
        assert len(requests) <= probe.ELEMENTS + 3 and max(requests) <= probe.LIMIT


def element(ident, body):
    return ident + (len(body) | 1 << 56).to_bytes(8, "big") + body


def matroska(*children):
    return element(b"\x1a\x45\xdf\xa3", b"") + element(b"\x18\x53\x80\x67", b"".join(children))


def track(*fields):
    return element(b"\x16\x54\xae\x6b", element(b"\xae", b"".join(element(*f) for f in fields)))


def test_languages():
    subtitle = (b"\x83", b"\x11")
    assert read(matroska(track(subtitle)))[2] == ["eng"]  # what an absent language means
    assert read(matroska(track(subtitle, (b"\x22\xb5\x9c", b"ger\0"), (b"\x22\xb5\x9d", b"en-GB"))))[2] == ["en"]
    assert read(matroska(track(subtitle, (b"\xb9", b"\0"))))[2] == []  # switched off
    assert read(matroska(track((b"\x83", b"\1" * 5000)))) is None


def test_tracks_after_many_or_large_elements():
    tracks = track((b"\x83", b"\x11"))
    assert read(matroska(element(b"\xec", bytes(200000)), tracks))[2] == ["eng"]
    assert read(matroska(*[element(b"\xec", b"")] * 5000, tracks)) is None
    assert read(matroska(element(b"\xec", bytes(probe.LIMIT)), tracks)) is None

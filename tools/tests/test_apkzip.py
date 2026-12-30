import struct
import zipfile

import pytest

from lanternlib import apkzip
from lanternlib.config import LanternError

Entry = apkzip.Entry.from_bytes


def test_round_trip_and_manifest_first(tmp_path):
    path = tmp_path / "a.apk"
    content = {"assets/b.txt": b"b" * 500, "AndroidManifest.xml": b"m", "assets/ü.bin": b"\0\1"}
    apkzip.write(path, [Entry(n, d) for n, d in content.items()])
    with zipfile.ZipFile(path) as archive:
        assert archive.testzip() is None
        assert archive.namelist()[0] == "AndroidManifest.xml"
        assert {n: archive.read(n) for n in archive.namelist()} == content
        assert {i.date_time for i in archive.infolist()} == {(1981, 1, 1, 1, 1, 2)}
    assert {e.name: e.content() for e in apkzip.read_raw(path)} == content


def test_order_of_input_does_not_matter(tmp_path):
    entries = [Entry(f"assets/{i}", bytes([i]) * 50) for i in range(9)]
    apkzip.write(tmp_path / "1", entries)
    apkzip.write(tmp_path / "2", entries[::-1])
    assert (tmp_path / "1").read_bytes() == (tmp_path / "2").read_bytes()


def test_stored_entries_are_aligned(tmp_path):
    path = tmp_path / "a.apk"
    apkzip.write(path, [Entry("a.txt", b"x" * 7, compress=False), Entry("resources.arsc", b"y" * 9),
                        Entry("lib/arm64-v8a/libx.so", b"\x7fELF" + b"z" * 99, compress=False)])
    data = path.read_bytes()
    with zipfile.ZipFile(path) as archive:
        for info in archive.infolist():
            name, extra = struct.unpack_from("<HH", data, info.header_offset + 26)
            start = info.header_offset + 30 + name + extra
            assert start % (16384 if info.filename.endswith(".so") else 4) == 0


def test_raw_copy_keeps_compressed_bytes(tmp_path):
    first, second = tmp_path / "1", tmp_path / "2"
    with zipfile.ZipFile(first, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as archive:
        archive.writestr("a", b"hello " * 1000)
    apkzip.write(second, apkzip.read_raw(first))
    assert next(apkzip.read_raw(second)).data == next(apkzip.read_raw(first)).data


@pytest.mark.parametrize("name", ["../x", "/x", "a/../../x", "a\\b", ""])
def test_unsafe_names(tmp_path, name):
    with pytest.raises(LanternError):
        apkzip.write(tmp_path / "a", [Entry(name, b"")])


def test_duplicate_and_corrupt_entries(tmp_path):
    with pytest.raises(LanternError, match="duplicate"):
        apkzip.write(tmp_path / "a", [Entry("a", b"1"), Entry("a", b"2")])
    entry = Entry("a", b"1", compress=False)
    entry.data = b"2"
    with pytest.raises(LanternError, match="corrupt"):
        entry.content()

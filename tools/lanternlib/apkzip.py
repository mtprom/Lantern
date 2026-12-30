"""Minimal deterministic APK (zip) reader and writer.

zipfile cannot copy an entry without decompressing it, cannot align entries and stores wall clock
data. This writer copies compressed bytes from the official APK untouched, aligns stored entries
and gives every entry the same timestamp, so the same inputs give the same bytes.
"""

import struct
import zipfile
import zlib

from .config import LanternError

LOCAL = struct.Struct("<IHHHHHIIIHH")
CENTRAL = struct.Struct("<IHHHHHHIIIHHHHHII")
END = struct.Struct("<IHHHHIIH")
DOS_DATE = (1 << 9) | (1 << 5) | 1  # 1981-01-01, what the Android Gradle plugin writes
DOS_TIME = (1 << 11) | (1 << 5) | 1
UTF8 = 0x800
# aapt2 and the Android Gradle plugin leave these uncompressed so that they can be mapped.
STORED_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".ogg", ".mp3", ".wav", ".ttf.gz")


class Entry:
    __slots__ = ("name", "method", "crc", "size", "data")

    def __init__(self, name, method, crc, size, data):
        self.name, self.method, self.crc, self.size, self.data = name, method, crc, size, data

    @classmethod
    def from_bytes(cls, name, content, compress=None):
        if compress is None:
            compress = not name.endswith(STORED_SUFFIXES) and name != "resources.arsc"
        crc = zlib.crc32(content)
        if compress:
            packer = zlib.compressobj(6, zlib.DEFLATED, -15)
            packed = packer.compress(content) + packer.flush()
            if len(packed) < len(content):
                return cls(name, zipfile.ZIP_DEFLATED, crc, len(content), packed)
        return cls(name, zipfile.ZIP_STORED, crc, len(content), content)

    def content(self):
        data = self.data if self.method == zipfile.ZIP_STORED else zlib.decompress(self.data, -15)
        if zlib.crc32(data) != self.crc or len(data) != self.size:
            raise LanternError(f"corrupt entry: {self.name}")
        return data


def read_raw(path, wanted=lambda name: True):
    """Yield entries of a zip without recompressing them."""
    with zipfile.ZipFile(path) as archive, open(path, "rb") as handle:
        for info in archive.infolist():
            if info.is_dir() or not wanted(info.filename):
                continue
            check_name(info.filename)
            if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                raise LanternError(f"{path}: {info.filename}: unsupported compression")
            if info.flag_bits & 1:
                raise LanternError(f"{path}: {info.filename}: encrypted entry")
            handle.seek(info.header_offset)
            head = LOCAL.unpack(handle.read(LOCAL.size))
            handle.seek(head[9] + head[10], 1)
            yield Entry(info.filename, info.compress_type, info.CRC, info.file_size,
                        handle.read(info.compress_size))


def check_name(name):
    if name.startswith("/") or "\\" in name or ".." in name.split("/") or not name:
        raise LanternError(f"unsafe entry name: {name!r}")


def alignment(entry):
    if entry.method != zipfile.ZIP_STORED:
        return 1
    return 16384 if entry.name.endswith(".so") else 4


def write(path, entries):
    """Write entries sorted by name, manifest first."""
    entries = sorted(entries, key=lambda e: (e.name != "AndroidManifest.xml", e.name))
    if len(entries) > 0xFFFE:
        raise LanternError("too many entries for a plain zip")
    central, previous = [], None
    with open(path, "wb") as out:
        for entry in entries:
            check_name(entry.name)
            if entry.name == previous:
                raise LanternError(f"duplicate entry: {entry.name}")
            previous = entry.name
            name = entry.name.encode("utf-8")
            flags = 0 if name.isascii() else UTF8
            offset = out.tell()
            pad = -(offset + LOCAL.size + len(name)) % alignment(entry)
            out.write(LOCAL.pack(0x04034B50, 20, flags, entry.method, DOS_TIME, DOS_DATE,
                                 entry.crc, len(entry.data), entry.size, len(name), pad))
            out.write(name + b"\0" * pad + entry.data)
            central.append(CENTRAL.pack(0x02014B50, 20, 20, flags, entry.method, DOS_TIME, DOS_DATE,
                                        entry.crc, len(entry.data), entry.size, len(name),
                                        0, 0, 0, 0, 0, offset) + name)
        start = out.tell()
        body = b"".join(central)
        out.write(body)
        out.write(END.pack(0x06054B50, 0, 0, len(central), len(central), len(body), start, 0))

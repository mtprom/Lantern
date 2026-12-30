"""Draws the plain texture of the setup screen (`lantern art` draws the icon), standard library only: python make_art.py <add-on folder>"""
import pathlib
import struct
import sys
import zlib


def png(size, pixel):
    rows = b"".join(b"\0" + b"".join(bytes(pixel(x, y)) for x in range(size[0])) for y in range(size[1]))

    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", *size, 8, 6, 0, 0, 0)) +
            chunk(b"IDAT", zlib.compress(rows, 9)) + chunk(b"IEND", b""))


FILES = {
    "resources/skins/default/media/lantern-white.png": lambda: png((8, 8), lambda x, y: (255, 255, 255, 255)),
}

if __name__ == "__main__":
    for name, draw in FILES.items():
        (pathlib.Path(sys.argv[1]) / name).write_bytes(draw())

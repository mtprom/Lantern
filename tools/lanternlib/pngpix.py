"""Reads PNG pixels, to compare artwork after aapt2 or Gradle recompressed it."""

import struct
import zlib

CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}


def _paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    return a if pa <= pb and pa <= pc else b if pb <= pc else c


def pixels(data):
    """(width, height, RGBA bytes). Transparent pixels are normalised to zero."""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG")
    pos, idat, palette, trns = 8, b"", b"", b""
    while pos < len(data):
        length, tag = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + length]
        pos += 12 + length
        if tag == b"IHDR":
            width, height, depth, colour, _, _, interlace = struct.unpack(">IIBBBBB", body)
        elif tag == b"PLTE":
            palette = body
        elif tag == b"tRNS":
            trns = body
        elif tag == b"IDAT":
            idat += body
    if interlace or depth > 8:
        raise ValueError("unsupported PNG layout")
    raw, channels = zlib.decompress(idat), CHANNELS[colour]
    step = max(1, channels * depth // 8)
    stride = (width * channels * depth + 7) // 8
    out, previous, at = bytearray(), bytearray(stride), 0
    for _ in range(height):
        kind, line = raw[at], bytearray(raw[at + 1:at + 1 + stride])
        at += 1 + stride
        if kind:
            for i in range(stride):
                left = line[i - step] if i >= step else 0
                up, corner = previous[i], previous[i - step] if i >= step else 0
                line[i] = (line[i] + (left if kind == 1 else up if kind == 2 else
                                      (left + up) // 2 if kind == 3 else
                                      _paeth(left, up, corner))) & 255
        previous = line
        if depth < 8:
            mask, unpacked = (1 << depth) - 1, bytearray()
            for x in range(width):
                bit = x * depth
                unpacked.append((line[bit >> 3] >> (8 - depth - (bit & 7))) & mask)
            samples = unpacked if colour == 3 else bytes(v * 255 // mask for v in unpacked)
        else:
            samples = line
        for x in range(width):
            px = samples[x * channels:(x + 1) * channels]
            if colour == 3:
                i = px[0]
                px = (*palette[i * 3:i * 3 + 3], trns[i] if i < len(trns) else 255)
            elif colour == 0:
                alpha = 0 if len(trns) >= 2 and trns[1] == px[0] and depth == 8 else 255
                px = (px[0], px[0], px[0], alpha)
            elif colour == 4:
                px = (px[0], px[0], px[0], px[1])
            elif colour == 2:
                hidden = len(trns) >= 6 and (trns[1], trns[3], trns[5]) == tuple(px)
                px = (*px, 0 if hidden else 255)
            out += bytes(px) if px[3] else b"\0\0\0\0"
    return width, height, bytes(out)


def same(one, two):
    return one == two or pixels(one) == pixels(two)

"""QR codes from scratch: byte mode, error correction level M, versions 1 to 10 (ISO/IEC 18004), and a PNG writer."""
import struct
import zlib

# Per version at level M: error correction bytes per block, then (blocks, data bytes per block) groups.
_BLOCKS = {
    1: (10, ((1, 16),)), 2: (16, ((1, 28),)), 3: (26, ((1, 44),)), 4: (18, ((2, 32),)), 5: (24, ((2, 43),)),
    6: (16, ((4, 27),)), 7: (18, ((4, 31),)), 8: (22, ((2, 38), (2, 39))), 9: (22, ((3, 36), (2, 37))),
    10: (26, ((4, 43), (1, 44))),
}
_ALIGN = {1: (), 2: (6, 18), 3: (6, 22), 4: (6, 26), 5: (6, 30), 6: (6, 34), 7: (6, 22, 38), 8: (6, 24, 42),
          9: (6, 26, 46), 10: (6, 28, 50)}

_EXP, _LOG = [0] * 512, [0] * 256
_x = 1
for _i in range(255):
    _EXP[_i] = _EXP[_i + 255] = _x
    _LOG[_x] = _i
    _x = (_x << 1) ^ (0x11D if _x & 0x80 else 0)


def _mul(a, b):
    return _EXP[_LOG[a] + _LOG[b]] if a and b else 0


def _ecc(data, count):
    generator = [1]
    for i in range(count):
        nxt = generator + [0]
        for j, coefficient in enumerate(generator):
            nxt[j + 1] ^= _mul(coefficient, _EXP[i])
        generator = nxt
    rest = [0] * count
    for byte in data:
        factor = byte ^ rest.pop(0)
        rest.append(0)
        for j in range(count):
            rest[j] ^= _mul(generator[j + 1], factor)
    return rest


def _capacity(version):
    return sum(n * size for n, size in _BLOCKS[version][1])


def _codewords(data, version):
    bits = "0100" + format(len(data), "08b" if version < 10 else "016b") + "".join(format(b, "08b") for b in data)
    total = _capacity(version) * 8
    bits += "0" * min(4, total - len(bits))
    bits += "0" * (-len(bits) % 8)
    out = [int(bits[i:i + 8], 2) for i in range(0, len(bits), 8)]
    pad = (0xEC, 0x11)
    out += [pad[i % 2] for i in range(total // 8 - len(out))]
    ecc_len, groups = _BLOCKS[version]
    blocks, at = [], 0
    for count, size in groups:
        for _ in range(count):
            blocks.append(out[at:at + size])
            at += size
    checks = [_ecc(block, ecc_len) for block in blocks]
    mixed = [b[i] for i in range(max(map(len, blocks))) for b in blocks if i < len(b)]
    return mixed + [c[i] for i in range(ecc_len) for c in checks]


def _bch(value, poly, shift):
    rest = value << shift
    while rest.bit_length() > shift:
        rest ^= poly << (rest.bit_length() - shift - 1)
    return value << shift | rest


_MASKS = (
    lambda r, c: (r + c) % 2 == 0, lambda r, c: r % 2 == 0, lambda r, c: c % 3 == 0, lambda r, c: (r + c) % 3 == 0,
    lambda r, c: (r // 2 + c // 3) % 2 == 0, lambda r, c: r * c % 2 + r * c % 3 == 0,
    lambda r, c: (r * c % 2 + r * c % 3) % 2 == 0, lambda r, c: ((r + c) % 2 + r * c % 3) % 2 == 0,
)


def _penalty(m):
    size, score = len(m), 0
    for rows in (m, [list(col) for col in zip(*m)]):
        for row in rows:
            text = "".join("1" if v else "0" for v in row)
            run = 1
            for i in range(1, size + 1):
                if i < size and text[i] == text[i - 1]:
                    run += 1
                else:
                    score += run - 2 if run >= 5 else 0
                    run = 1
            for pattern in ("10111010000", "00001011101"):
                at = text.find(pattern)
                while at >= 0:
                    score += 40
                    at = text.find(pattern, at + 1)
    for r in range(size - 1):
        for c in range(size - 1):
            if m[r][c] == m[r][c + 1] == m[r + 1][c] == m[r + 1][c + 1]:
                score += 3
    dark = sum(map(sum, m)) * 100 / (size * size)
    return score + 10 * int(abs(dark - 50) / 5)


def encode(text):
    """Matrix of booleans (True is dark), without the quiet zone."""
    data = text.encode("utf-8")
    for version in _BLOCKS:
        if len(data) + (2 if version < 10 else 3) <= _capacity(version):
            break
    else:
        raise ValueError("too long for a QR code")
    size = 17 + 4 * version
    grid = [[None] * size for _ in range(size)]

    for row, col in ((3, 3), (3, size - 4), (size - 4, 3)):
        for r in range(row - 4, row + 5):
            for c in range(col - 4, col + 5):
                if 0 <= r < size and 0 <= c < size:
                    grid[r][c] = max(abs(r - row), abs(c - col)) not in (2, 4)
    for i in range(8, size - 8):
        grid[6][i] = grid[i][6] = i % 2 == 0
    spots = _ALIGN[version]
    for row in spots:
        for col in spots:
            if (row, col) in ((6, 6), (6, spots[-1]), (spots[-1], 6)):
                continue
            for r in range(row - 2, row + 3):
                for c in range(col - 2, col + 3):
                    grid[r][c] = max(abs(r - row), abs(c - col)) != 1
    if version >= 7:
        info = _bch(version, 0x1F25, 12)
        for i in range(18):
            grid[i // 3][size - 11 + i % 3] = grid[size - 11 + i % 3][i // 3] = bool(info >> i & 1)

    def put_format(target, mask):
        bits = _bch(mask, 0x537, 10) ^ 0x5412  # level M is 00
        for i in range(15):
            bit = bool(bits >> i & 1)
            # Around the top left finder.
            if i < 6:
                target[i][8] = bit
            elif i < 8:
                target[i + 1][8] = bit
            elif i == 8:
                target[8][7] = bit
            else:
                target[8][14 - i] = bit
            # Split between the other two.
            if i < 8:
                target[8][size - 1 - i] = bit
            else:
                target[size - 15 + i][8] = bit
        target[size - 8][8] = True

    put_format(grid, 0)
    fixed = [[cell is not None for cell in row] for row in grid]
    stream = iter("".join(format(b, "08b") for b in _codewords(data, version)))
    upward, col = True, size - 1
    while col > 0:
        if col == 6:
            col -= 1
        for r in (range(size - 1, -1, -1) if upward else range(size)):
            for c in (col, col - 1):
                if not fixed[r][c]:
                    grid[r][c] = next(stream, "0") == "1"
        upward, col = not upward, col - 2

    best = None
    for number, rule in enumerate(_MASKS):
        trial = [[cell ^ (not fixed[r][c] and rule(r, c)) for c, cell in enumerate(row)] for r, row in enumerate(grid)]
        put_format(trial, number)
        score = _penalty(trial)
        if best is None or score < best[0]:
            best = (score, trial)
    return best[1]


def png(matrix, scale=12, quiet=4):
    """One bit per pixel greyscale PNG."""
    size = (len(matrix) + 2 * quiet) * scale
    blank = b"\0" + b"\xff" * ((size + 7) // 8)
    rows = [blank] * (quiet * scale)
    for row in matrix:
        bits = "1" * (quiet * scale) + "".join(("0" if cell else "1") * scale for cell in row) + "1" * (quiet * scale)
        bits += "1" * (-len(bits) % 8)
        rows += [b"\0" + int(bits, 2).to_bytes(len(bits) // 8, "big")] * scale
    rows += [blank] * (quiet * scale)

    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 1, 0, 0, 0, 0)) +
            chunk(b"IDAT", zlib.compress(b"".join(rows), 9)) + chunk(b"IEND", b""))

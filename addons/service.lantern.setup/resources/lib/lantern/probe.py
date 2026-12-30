"""Reads picture size and subtitle languages from the start of a Matroska file. Pure: takes a function that reads bytes.

Kodi learns these only when a title is shown in a list or played, and never for the copies it hides behind another one.
"""
SEGMENT, TRACKS, ENTRY, VIDEO, CLUSTER = 0x18538067, 0x1654AE6B, 0xAE, 0xE0, 0x1F43B675
TYPE, LANGUAGE, LANGUAGE_BCP47, WIDTH, HEIGHT = 0x83, 0x22B59C, 0x22B59D, 0xB0, 0xBA
ENABLED, FORCED = 0xB9, 0x55AA
SUBTITLE = 0x11
LIMIT = 4 * 1024 * 1024
ELEMENTS = 100  # looked at before giving up, each can be a request to the server


def _number(data, at, marker):
    """An EBML number at `at`: (value, next position). IDs keep their length marker, sizes lose it."""
    if at >= len(data) or not data[at]:
        raise ValueError("not Matroska")
    length = 9 - data[at].bit_length()
    raw = data[at:at + length]
    if len(raw) < length:
        raise ValueError("cut short")
    value = int.from_bytes(raw, "big")
    if not marker:
        value &= (1 << 7 * length) - 1
        if value == (1 << 7 * length) - 1:
            value = None  # unknown size, written by live muxers
    return value, at + length


def _children(data, at, end):
    while at < end:
        ident, at = _number(data, at, True)
        size, at = _number(data, at, False)
        stop = end if size is None else min(end, at + size)
        yield ident, at, stop
        at = stop


def _integer(value):
    if len(value) > 8:
        raise ValueError("not a number")
    return int.from_bytes(value, "big")


def _language(value):
    return value.rstrip(b"\0").decode("ascii", "replace").partition("-")[0][:16]


def _track(data, at, end):
    kind, language, better, size, whole = 0, "eng", "", (0, 0), True  # eng is what the format means by an absent language
    for ident, start, stop in _children(data, at, end):
        value = data[start:stop]
        if ident == TYPE:
            kind = _integer(value)
        elif ident == LANGUAGE:
            language = _language(value)
        elif ident == LANGUAGE_BCP47:
            better = _language(value)
        elif ident == ENABLED:
            whole = whole and _integer(value) != 0
        elif ident == FORCED:  # translates only what is foreign in the film
            whole = whole and _integer(value) == 0
        elif ident == VIDEO:
            sides = {i: _integer(data[a:b]) for i, a, b in _children(data, start, stop) if i in (WIDTH, HEIGHT)}
            size = sides.get(WIDTH, 0), sides.get(HEIGHT, 0)
    return kind, better or language, size, whole


def matroska(read):
    """(width, height, [languages of full subtitles]) or None if the file does not tell. read(offset, size) returns bytes."""
    head = read(0, 64 * 1024)
    if head[:4] != b"\x1a\x45\xdf\xa3":
        return None

    def get(offset, size):
        return head[offset:offset + size] if offset + size <= len(head) else read(offset, size)
    try:
        _, at = _number(head, 0, True)
        size, at = _number(head, at, False)
        at += size
        ident, at = _number(head, at, True)
        if ident != SEGMENT:
            return None
        _, at = _number(head, at, False)
        for _ in range(ELEMENTS):
            data = get(at, 16)
            ident, start = _number(data, 0, True)
            size, start = _number(data, start, False)
            if ident == CLUSTER or size is None:
                return None
            if ident == TRACKS:
                body = get(at + start, size) if size <= LIMIT else b""
                if len(body) < size:
                    return None
                tracks = [_track(body, a, b) for i, a, b in _children(body, 0, size) if i == ENTRY]
                width, height = next((s for _, _, s, _ in tracks if s[0]), (0, 0))
                return width, height, [lang for kind, lang, _, whole in tracks if kind == SUBTITLE and whole]
            at += start + size
            if at > LIMIT:
                return None
    except (ValueError, TypeError):
        pass
    return None

"""Read M3U playlists. Pure standard library.

A playlist is untrusted text. Only the parts named here are used: names, groups, logos, stream addresses and five request
headers. #KODIPROP lines are ignored, because they can choose add-ons and options that decide how a stream is opened.
"""
import hashlib
import re
from collections import namedtuple
from urllib.parse import quote, unquote, unquote_plus, urljoin, urlsplit

MAX_LINE = 16 * 1024
MAX_CHANNELS = 100_000
MAX_NAME = 120
MAX_URL = 4096
SCHEMES = ("http", "https", "rtmp", "rtsp", "udp", "rtp")
# Kodi reads the options after "|" also as switches, such as verifypeer. These are plain headers.
HEADERS = {name.lower(): name for name in ("User-Agent", "Referer", "Origin", "Cookie", "Authorization")}
# What may be played from the folder of a playlist file. Not .strm and the like, which lead anywhere.
MEDIA = (".ts", ".m2ts", ".mts", ".mp4", ".m4v", ".mkv", ".webm", ".mov", ".avi", ".mpg", ".mpeg", ".flv", ".mp3", ".aac", ".m4a")

_INVISIBLE = re.compile("[\\x00-\\x1f\\x7f-\\x9f\u200b\u200e\u200f\u2028-\u202e\u2060-\u2069\ufeff\ufffe\uffff\ud800-\udfff]")
_MARKUP = re.compile(r"\[/?(?:B|I|LIGHT|UPPERCASE|LOWERCASE|CAPITALIZE|COLOR|TABS|CR)(?:[ =][^\[\]]*)?\]", re.I)
_ATTRIBUTE = re.compile(r"""([A-Za-z0-9_-]+)=(?:"([^"]*)"|'([^']*)'|([^\s"',]+))""")
_SCHEME = re.compile(r"([A-Za-z][A-Za-z0-9+.\-]*):")
_HLS = ("#EXT-X-TARGETDURATION", "#EXT-X-STREAM-INF", "#EXT-X-MEDIA-SEQUENCE")

Channel = namedtuple("Channel", "id name groups logo url headers")  # headers: ((name, value), ...)


class NotPlaylist(ValueError):
    """The text is something else, or lists nothing that can be played."""


class IsStream(ValueError):
    """The address is one HLS stream, not a list of channels."""


def plain(text, limit=MAX_NAME):
    """A name from a playlist without the formatting Kodi would act on."""
    text = _MARKUP.sub(" ", _INVISIBLE.sub(" ", text)).replace("[", "(").replace("]", ")")
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def digest(*parts):
    return hashlib.sha256("\0".join(parts).encode("utf-8", "replace")).hexdigest()[:16]


def web_address(text, schemes=("http", "https")):
    """The address in the one spelling we use, or None if it is not an acceptable one."""
    text = text.strip()
    if len(text) > MAX_URL or _INVISIBLE.search(text) or "\\" in text or "|" in text:
        return None
    try:
        parts = urlsplit(text)
        parts.port  # raises ValueError if it is not a number
        if parts.scheme.lower() not in schemes or not parts.hostname:
            return None
        netloc = parts.netloc if parts.netloc.isascii() else parts.netloc.encode("idna").decode()
    except (ValueError, UnicodeError):
        return None
    if re.search(r"[\s\"<>^`{}]", netloc):
        return None
    rest = text.split("://", 1)[1][len(parts.netloc):].split("#", 1)[0]
    return "%s://%s%s" % (parts.scheme.lower(), netloc, quote(rest, safe="/%:@!$&'()*+,;=~-._?[]"))


def _join(base, text):
    try:
        return web_address(urljoin(base, text))
    except ValueError:
        return None


def header_value(text):
    """One line of printable text; a line break would start another header."""
    return _INVISIBLE.sub("", text).strip()[:1000]


def stream(text, base):
    """(address, headers) of an entry, or None if it must not be played.

    base is the address of the playlist, or the folder of a playlist file with its separator at the end.
    """
    address, _, options = text.partition("|")
    address = address.strip()
    scheme = _SCHEME.match(address)
    if scheme:
        address = web_address(address, SCHEMES)
    elif base.startswith(("http://", "https://")):
        address = _join(base, address)
    else:
        parts = address.replace("\\", "/").split("/")
        if (parts[0] == "" or ".." in parts or _INVISIBLE.search(address) or not parts[-1].lower().endswith(MEDIA)):
            return None
        address = base + address
    if not address:
        return None
    headers = {}
    if address.startswith(("http://", "https://")):
        for option in options.split("&"):
            key, _, value = option.partition("=")
            name = HEADERS.get(unquote(key).strip().lower())
            value = header_value(unquote_plus(value) if name == "User-Agent" else unquote(value))
            if name and value:
                headers[name] = value
    return address, headers


def with_headers(address, headers):
    """Kodi's own notation for an address with request headers."""
    if not headers:
        return address
    return address + "|" + "&".join("%s=%s" % (name, quote(value, safe="")) for name, value in headers)


def entry(line):
    """(attributes, name) of an #EXTINF line. The name follows the first comma outside quotes."""
    text = line.partition(":")[2]
    parts, at, comma = text.split('"'), 0, -1
    if len(parts) % 2:  # else a quote is missing its other half
        for index, part in enumerate(parts):
            found = -1 if index % 2 else part.find(",")
            if found >= 0:
                comma = at + found
                break
            at += len(part) + 1
    else:
        comma = text.rfind(",")
    head, name = (text, "") if comma < 0 else (text[:comma], text[comma + 1:])
    found = {}
    for key, *values in _ATTRIBUTE.findall(head):
        found.setdefault(key.lower(), next((v for v in values if v), ""))
    return found, plain(name)


def secrets(address):
    """The parts of the playlist address that identify the customer."""
    parts = urlsplit(address)
    values = [unquote(option.partition("=")[2]) for option in parts.query.split("&")]
    folders = [unquote(p) for p in parts.path.split("/") if not p.lower().endswith((".m3u", ".m3u8", ".php"))]
    return {v for v in values if len(v) >= 5 and v.lower() not in ("m3u_plus", "mpegts")} | {f for f in folders if len(f) >= 8}


def logo(text, base, private):
    """Kodi writes the address of a picture that it cannot load to its log, so one with a login in it is not used."""
    if not base.startswith(("http://", "https://")) and not _SCHEME.match(text):
        return ""
    address = _join(base, text.strip()) if text.strip() else None
    if not address or "@" in urlsplit(address).netloc or any(p in unquote(address) for p in private):
        return ""
    return address


def lines(source):
    """Lines of text from a binary file. A line that is too long to be sensible is left out."""
    first, whole = True, True
    while True:
        data = source.readline(MAX_LINE)
        if not data:
            return
        ends = data.endswith(b"\n")
        if whole and (ends or len(data) < MAX_LINE):
            if first and data.startswith(b"\xef\xbb\xbf"):
                data = data[3:]
            first = False
            try:
                text = data.decode("utf-8")
            except UnicodeDecodeError:
                text = data.decode("cp1252", "replace")
            # Files from old Macs and broken exports end lines with CR alone.
            for part in text.split("\r"):
                if part.strip():
                    yield part.strip()
        whole = ends


def parse(source, base, name_missing="Channel %d", private=()):
    """Yield the channels of a playlist. Raises NotPlaylist, or IsStream, which can come after some channels."""
    known, ids, count, header = set(), {}, 0, False
    info, group, options = None, "", {}
    for line in lines(source):
        upper = line[:24].upper()
        if upper.startswith("#EXTM3U"):
            header = True
        elif upper.startswith("#EXTINF"):
            header, info = True, entry(line)
        elif upper.startswith("#EXTGRP:"):
            group = line[8:]
        elif upper.startswith("#EXTVLCOPT:"):
            key, _, value = line[11:].partition("=")
            name = {"http-user-agent": "User-Agent", "http-referrer": "Referer", "http-referer": "Referer"}.get(key.strip().lower())
            if name and header_value(value):
                options[name] = header_value(value)
        elif upper.startswith(_HLS):
            raise IsStream()
        elif not line.startswith("#"):
            if not header and not _SCHEME.match(line):
                raise NotPlaylist()  # a web page, for example
            attributes, name = info or ({}, "")
            target = stream(line, base)
            chosen, more = group, options
            info, group, options = None, "", {}
            if not target:
                continue
            address, headers = target
            if address.startswith(("http://", "https://")):
                headers = {**more, **headers}
            headers = tuple(sorted(headers.items()))
            groups = attributes.get("group-title") or chosen
            groups = tuple(dict.fromkeys(filter(None, (plain(g, 80) for g in groups.split(";")))))
            name = name or plain(attributes.get("tvg-name", ""))
            same = digest(name, address, repr(headers), *groups)
            if same in known:
                continue
            known.add(same)
            count += 1
            # Not made from the address: that is private, and it changes when the provider hands out a new one.
            ident = digest(attributes.get("tvg-id", ""), name, *groups)
            ids[ident] = ids.get(ident, 0) + 1
            if ids[ident] > 1:
                ident = digest(ident, str(ids[ident]))
            yield Channel(ident, name or name_missing % count, groups, logo(attributes.get("tvg-logo", ""), base, private),
                          address, headers)
            if count >= MAX_CHANNELS:
                return
    if not count:
        raise NotPlaylist()

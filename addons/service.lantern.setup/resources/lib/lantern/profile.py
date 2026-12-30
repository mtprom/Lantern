"""Parse and validate provisioning profiles.

Pure standard library. `distro/profile.schema.json` is the normative description of the shape; this module adds the
rules JSON Schema cannot express (duplicate keys, URL structure, clashes between logins).

Messages in ProfileError never contain a password, so they are safe to log and to show.
"""
import hashlib
import ipaddress
import json
import re
from collections import namedtuple
from urllib.parse import quote, urlsplit

VERSION = 1
MAX_BYTES = 64 * 1024
MAX_SOURCES = 32
MAX_NAME = 80
MAX_URL = 1024
MAX_LOGIN = 256
MAX_LIVE_TV = 2048

SCHEMES = ("smb", "nfs", "dav", "davs", "http", "https")
CONTENT = ("movies", "tvshows", "musicvideos", "music", "mixed")

# Settings a profile may change: comfort settings only. Nothing here can install or run code, open a network service,
# change a password, or select an add-on other than a language pack.
_LANG = re.compile(r"resource\.language\.[a-z]{2,3}(_[a-z]{2,4})?(@[a-z]+)?\Z")
_WORDS = re.compile(r"[A-Za-z0-9 ()_.\-]{1,64}\Z")
SETTINGS = {
    "locale.language": _LANG,
    "locale.country": _WORDS,
    "locale.audiolanguage": _WORDS,
    "locale.subtitlelanguage": _WORDS,
    "videolibrary.updateonstartup": bool,
    "videolibrary.backgroundupdate": bool,
    "musiclibrary.updateonstartup": bool,
    "musiclibrary.backgroundupdate": bool,
    "musiclibrary.downloadinfo": bool,
    "videoplayer.adjustrefreshrate": (0, 3),
    "videoplayer.preferdefaultflag": bool,
    "audiooutput.passthrough": bool,
    "filelists.showparentdiritems": bool,
    "screensaver.time": (1, 60),
}

_HOST = re.compile(r"(?=.{1,253}\Z)[A-Za-z0-9_](?:[A-Za-z0-9_\-]{0,62})(?:\.[A-Za-z0-9_][A-Za-z0-9_\-]{0,62})*\.?\Z")
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029\u202a-\u202e\u2066-\u2069\ufffe\uffff\ud800-\udfff]")

Url = namedtuple("Url", "scheme host port path")


class ProfileError(ValueError):
    """The profile is not acceptable. str() is safe to show."""


class Source(namedtuple("Source", "name url content username password")):
    __slots__ = ()

    def __repr__(self):
        return "Source(name=%r, url=%r, content=%r, login=%s)" % (
            self.name, self.url, self.content, "yes" if self.username else "no")

    __str__ = __repr__

    @property
    def parts(self):
        return split_url(self.url)


class Profile(namedtuple("Profile", "name sources settings autoplay live_tv", defaults=("",))):
    """live_tv is the address of a playlist. It usually holds a login, so it is as secret as a password."""
    __slots__ = ()

    def __repr__(self):
        return "Profile(name=%r, sources=%r, settings=%r, autoplay=%r, live_tv=%s)" % (
            self.name, self.sources, self.settings, self.autoplay, "yes" if self.live_tv else "no")

    __str__ = __repr__

    @property
    def hosts(self):
        """Host names in order of appearance, without repeats."""
        live = [urlsplit(self.live_tv).hostname] if self.live_tv else []
        return list(dict.fromkeys([s.parts.host for s in self.sources] + live))

    def to_dict(self):
        out = {"version": VERSION, "name": self.name, "sources": [], "settings": dict(self.settings),
               "autoplay": self.autoplay}
        for source in self.sources:
            item = {"name": source.name, "url": source.url, "content": source.content}
            if source.username:
                item["username"] = source.username
                item["password"] = source.password
            out["sources"].append(item)
        if self.live_tv:
            out["live_tv"] = self.live_tv
        return out

    def content_hash(self):
        """The same meaning gives the same hash, whatever the key order, white space or omitted defaults."""
        text = json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        return hashlib.sha256(text.encode("ascii")).hexdigest()


def _text(value, where, limit, empty_ok=False):
    if not isinstance(value, str):
        raise ProfileError("%s must be text" % where)
    if len(value) > limit:
        raise ProfileError("%s is longer than %d characters" % (where, limit))
    if not value.strip() and not (empty_ok and value == ""):
        raise ProfileError("%s must not be empty" % where)
    if _CONTROL.search(value):
        raise ProfileError("%s contains characters that are not allowed" % where)
    return value


def _keys(obj, where, required, optional):
    if not isinstance(obj, dict):
        raise ProfileError("%s must be an object" % where)
    for key in required:
        if key not in obj:
            raise ProfileError("%s is missing \"%s\"" % (where, key))
    for key in obj:
        if key not in required and key not in optional:
            raise ProfileError("%s has an unknown field \"%s\"" % (where, _CONTROL.sub("?", key[:40])))


def split_url(url):
    """Split an already normalised URL."""
    scheme, rest = url.split("://", 1)
    netloc, _, path = rest.partition("/")
    if netloc.startswith("["):
        host, _, port = netloc[1:].partition("]")
        port = port[1:]
    else:
        host, _, port = netloc.partition(":")
    return Url(scheme, host, int(port) if port else None, "/" + path)


def _server(netloc, where):
    """Check host[:port] and return its one spelling."""
    if netloc.startswith("["):
        address, bracket, port = netloc[1:].partition("]")
        try:
            host = "[%s]" % ipaddress.IPv6Address(address)
        except ValueError:
            raise ProfileError("%s has an invalid IPv6 address" % where) from None
        if not bracket or (port and not port.startswith(":")):
            raise ProfileError("%s has an invalid server name" % where)
        port = port[1:] if port else ""
        has_port = netloc.endswith(":") or bool(port)
    else:
        host, colon, port = netloc.partition(":")
        has_port = bool(colon)
        host = host.lower()
        if not _HOST.match(host):
            raise ProfileError("%s has an invalid server name" % where)
    if has_port:
        if not re.match(r"[0-9]{1,5}\Z", port) or not 1 <= int(port) <= 65535:
            raise ProfileError("%s has an invalid port" % where)
        host += ":%d" % int(port)
    return host


def playlist_url(url, where="live_tv"):
    """Check the address of a Live TV playlist. Unlike a folder it may have a query, and it stays as the provider wrote it."""
    _text(url, where, MAX_LIVE_TV)
    match = re.match(r"([Hh][Tt][Tt][Pp][Ss]?)://([^/?]*)([/?].*)?\Z", url)
    if not match:
        raise ProfileError("%s must be an address that starts with http:// or https://" % where)
    if "@" in match.group(2):
        raise ProfileError("%s must not contain a user name before the server name" % where)
    if re.search(r"[\s|\\#]", url):
        raise ProfileError("%s contains a character that is not allowed in an address" % where)
    rest = quote(match.group(3) or "/", safe="/%:@!$&'()*+,;=~-._?[]")
    return "%s://%s%s" % (match.group(1).lower(), _server(match.group(2), where), rest)


def normalise_url(url, where="url"):
    """Check a source URL and return the one spelling used everywhere (lower case scheme and host, trailing slash).

    In smb and nfs URLs the path is literal text, as in Kodi: a space is a space, and %20 is three characters.
    In http(s) and dav(s) URLs the path is percent-encoded; characters that need it are encoded here.
    """
    _text(url, where, MAX_URL)
    match = re.match(r"([A-Za-z][A-Za-z0-9+.\-]*)://([^/]*)(/.*)?\Z", url)
    if not match:
        raise ProfileError("%s is not a complete address such as smb://server/folder/" % where)
    scheme, netloc, path = match.group(1).lower(), match.group(2), match.group(3) or "/"
    if scheme not in SCHEMES:
        raise ProfileError("%s uses \"%s\", which is not supported (use %s)" % (where, scheme[:20], ", ".join(SCHEMES)))
    if "@" in netloc or ";" in netloc:
        raise ProfileError("%s must not contain a user name or password; use the separate fields" % where)
    host = _server(netloc, where)
    # '|' starts request headers and '?' starts options in Kodi's own URL parser (xbmc/URL.cpp, CURL::Parse).
    banned = "|?\\" if scheme in ("smb", "nfs") else "|?#;\\"
    if any(c in banned for c in path):
        raise ProfileError("%s contains a character that is not allowed in a folder address (%s)" % (where, " ".join(banned)))
    if scheme not in ("smb", "nfs"):
        if re.search(r"%(?![0-9A-Fa-f]{2})", path) or re.search(r"%(0[0-9A-Fa-f]|1[0-9A-Fa-f]|7[Ff])", path):
            raise ProfileError("%s has invalid percent encoding" % where)
        path = quote(path, safe="/%:@!$&'()*+,=~-._")
    lowered = path.lower().replace("%2e", ".")
    if any(part in (".", "..") for part in lowered.split("/")):
        raise ProfileError("%s must not contain . or .. folders" % where)
    path = re.sub(r"/{2,}", "/", path)
    if not path.endswith("/"):
        path += "/"
    if scheme in ("smb", "nfs") and path == "/":
        raise ProfileError("%s needs a shared folder after the server name" % where)
    return "%s://%s%s" % (scheme, host, path)


def _source(obj, where):
    _keys(obj, where, ("name", "url", "content"), ("username", "password"))
    name = _text(obj["name"], where + ".name", MAX_NAME).strip()
    url = normalise_url(obj["url"], where + ".url")
    if not isinstance(obj["content"], str) or obj["content"] not in CONTENT:
        raise ProfileError("%s.content must be one of %s" % (where, ", ".join(CONTENT)))
    username = _text(obj.get("username", ""), where + ".username", MAX_LOGIN, empty_ok=True)
    password = _text(obj.get("password", ""), where + ".password", MAX_LOGIN, empty_ok=True)
    if password and not username:
        raise ProfileError("%s has a password but no user name" % where)
    if username and url.startswith("nfs:"):
        raise ProfileError("%s: NFS does not use a user name and password" % where)
    return Source(name, url, obj["content"], username, password)


def _setting(key, value):
    rule = SETTINGS.get(key)
    if rule is None:
        raise ProfileError("the setting \"%s\" cannot be changed by a profile" % _CONTROL.sub("?", key[:60]))
    if rule is bool:
        good = isinstance(value, bool)
    elif isinstance(rule, tuple):
        good = isinstance(value, int) and not isinstance(value, bool) and rule[0] <= value <= rule[1]
    else:
        good = isinstance(value, str) and rule.match(value) is not None
    if not good:
        raise ProfileError("the setting \"%s\" has a value that is not allowed" % key)
    return value


def lookup_key(url):
    """The key Kodi's password store uses for a URL. The port is ignored there (CPasswordManager::GetLookupPath)."""
    parts = split_url(url)
    return "%s://%s/%s" % (parts.scheme, parts.host, parts.path[1:].split("/", 1)[0])


def validate(obj):
    """Turn a decoded JSON value into a Profile or raise ProfileError."""
    _keys(obj, "the profile", ("version", "sources"), ("name", "settings", "autoplay", "live_tv"))
    if type(obj["version"]) is not int or obj["version"] != VERSION:
        raise ProfileError("only profile version %d is supported" % VERSION)
    name = _text(obj.get("name", ""), "name", MAX_NAME, empty_ok=True).strip()
    if not isinstance(obj["sources"], list):
        raise ProfileError("sources must be a list")
    if len(obj["sources"]) > MAX_SOURCES:
        raise ProfileError("a profile can have at most %d sources" % MAX_SOURCES)
    sources = tuple(_source(item, "sources[%d]" % i) for i, item in enumerate(obj["sources"]))
    seen, logins = set(), {}
    for source in sources:
        if source.url in seen:
            raise ProfileError("the address %s is listed twice" % source.url)
        seen.add(source.url)
        login = (source.username, source.password)
        if logins.setdefault(lookup_key(source.url), login) != login:
            raise ProfileError("%s has two different logins; Kodi keeps one per shared folder" % lookup_key(source.url))
    settings = obj.get("settings", {})
    if not isinstance(settings, dict):
        raise ProfileError("settings must be an object")
    settings = {key: _setting(key, settings[key]) for key in sorted(settings)}
    live_tv = playlist_url(obj["live_tv"]) if "live_tv" in obj else ""
    if not sources and not settings and not live_tv:
        raise ProfileError("the profile is empty")
    autoplay = obj.get("autoplay")
    if autoplay not in (None, "first"):
        raise ProfileError("autoplay must be null or \"first\"")
    return Profile(name, sources, settings, autoplay, live_tv)


def _no_duplicates(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ProfileError("the field \"%s\" appears twice" % _CONTROL.sub("?", key[:40]))
        out[key] = value
    return out


def _no_constant(name):
    raise ProfileError("%s is not valid JSON" % name)


def parse(data):
    """Parse bytes or text."""
    if isinstance(data, str):
        data = data.encode("utf-8", "surrogatepass")
    if len(data) > MAX_BYTES:
        raise ProfileError("the profile is larger than %d KB" % (MAX_BYTES // 1024))
    try:
        obj = json.loads(data.decode("utf-8-sig"), object_pairs_hook=_no_duplicates, parse_constant=_no_constant)
    except ProfileError:
        raise
    except UnicodeDecodeError:
        raise ProfileError("the profile is not UTF-8 text") from None
    except (ValueError, RecursionError):
        raise ProfileError("the profile is not valid JSON") from None
    return validate(obj)

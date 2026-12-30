"""Merge entries into Kodi's sources.xml and passwords.xml. Pure: text in, text out."""
import re
import xml.etree.ElementTree as ET
from urllib.parse import quote

from .profile import lookup_key, split_url

# Order and set of sections Kodi itself writes (xbmc/settings/MediaSourceSettings.cpp, Save).
SECTIONS = ("programs", "video", "music", "pictures", "files", "games")


class BadXml(ValueError):
    """The existing file cannot be parsed. Kodi cannot load it either."""


# Characters XML 1.0 cannot hold, not even escaped. ElementTree writes them anyway and nothing can read the file then.
_ILLEGAL = re.compile("[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")


def _load(data, tag):
    if not data or not data.strip():
        return ET.Element(tag)
    try:
        root = ET.fromstring(data, ET.XMLParser(target=ET.TreeBuilder(insert_comments=True)))
    except (ET.ParseError, ValueError) as err:
        raise BadXml("cannot parse the existing <%s> file: %s" % (tag, err)) from None
    if not isinstance(root.tag, str) or root.tag.lower() != tag:
        raise BadXml("the existing file does not contain <%s>" % tag)
    return root


def _dump(root):
    ET.indent(root, "    ")
    return b'<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>\n' + ET.tostring(root, "utf-8") + b"\n"


def _same(url):
    """Comparable form of a URL, tolerant of a missing slash and of the case of the host."""
    scheme, sep, rest = (url or "").strip().partition("://")
    if not sep:
        return url
    host, _, path = rest.partition("/")
    return "%s://%s/%s/" % (scheme.lower(), host.lower(), path.strip("/"))


def merge_sources(data, entries):
    """Add (section, name, url) entries. Existing sources are kept as they are. Returns None if nothing changes."""
    root = _load(data, "sources")
    changed = False
    for section, name, url in entries:
        if _ILLEGAL.search(url):
            raise ValueError("a folder name cannot be stored")
        name = _ILLEGAL.sub("", name) or "Media"
        node = root.find(section)
        if node is None:
            node = ET.SubElement(root, section)
            ET.SubElement(node, "default", pathversion="1")
        paths = {_same(p.text) for p in node.iter("path")}
        if _same(url) in paths:
            continue
        names = {(n.text or "").lower() for n in node.iter("name")}
        unique, count = name, 2
        while unique.lower() in names:
            unique, count = "%s (%d)" % (name, count), count + 1
        source = ET.SubElement(node, "source")
        ET.SubElement(source, "name").text = unique
        ET.SubElement(source, "path", pathversion="1").text = url
        ET.SubElement(source, "allowsharing").text = "true"
        changed = True
    return _dump(root) if changed else None


def with_login(url, username, password):
    """Kodi's form of a URL with a login in it. Only ever passed to Kodi's file layer or written to passwords.xml."""
    if not username:
        return url
    parts = split_url(url)
    login = username
    if parts.scheme == "smb":
        domain, sep, user = username.replace("/", "\\").partition("\\")
        login = "%s;%s" % (quote(domain, safe=""), quote(user, safe="")) if sep else quote(username, safe="")
    else:
        login = quote(username, safe="")
    scheme, rest = url.split("://", 1)
    return "%s://%s:%s@%s" % (scheme, login, quote(password, safe=""), rest)


def merge_passwords(data, logins):
    """Add or replace (url, username, password) logins. Returns None if nothing changes."""
    root = _load(data, "passwords")
    changed = False
    for url, username, password in logins:
        if not username:
            continue
        key = lookup_key(url)
        wanted = with_login(key, username, password)
        for path in root.findall("path"):
            if path.findtext("from") == key:
                target = path.find("to")
                if target is None:
                    target = ET.SubElement(path, "to", pathversion="1")
                if target.text != wanted or target.get("urlencoded"):
                    target.attrib.pop("urlencoded", None)
                    target.text = wanted
                    changed = True
                break
        else:
            path = ET.SubElement(root, "path")
            ET.SubElement(path, "from", pathversion="1").text = key
            ET.SubElement(path, "to", pathversion="1").text = wanted
            changed = True
    return _dump(root) if changed else None

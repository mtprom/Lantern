#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Looks for private data in folders and APKs (or other zip, .tar.gz files) before they are published.

Usage: tools/privacy_scan.py PATH... [--word REGEX]... [--history] [--verbose]

Prints every finding and exits with 1 if there is one that ALLOWED does not cover. --word adds names or
hosts that must not appear; they are given on the command line because this file is public. --history also
scans the authors, messages and changes in the git history of each folder.
"""

import argparse
import re
import subprocess
import sys
import tarfile
import zipfile
from collections import Counter
from pathlib import Path

RULES = [(kind, re.compile(pattern)) for kind, pattern in (
    ("e-mail address", rb"(?<![\w.%+-])[A-Za-z0-9._%+-]{2,64}@(?:[A-Za-z0-9-]{1,63}\.)+[A-Za-z]{2,12}\b"),
    ("session link", rb"claude\.ai/[\w/.-]+|Claude-Session|\bsession_[0-9A-Za-z]{20,}"),
    ("private path", rb"(?<!special:/)/home/[A-Za-z0-9_.-]+/[\w./+-]*|/Users/[A-Za-z0-9_.-]+/[\w./+-]*|(?<![\w.])/root/[\w./+-]+"
                     rb"|/mnt/project-files[\w./-]*|[A-Z]:\\\\?Users\\\\?\w+"),
    ("internal host", rb"\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:internal|corp|intranet)\b(?!\()|proxy-injected|\.ccr/"),
    ("private key", rb"-----BEGIN (?:RSA |EC |DSA |OPENSSH |ENCRYPTED )?PRIVATE KEY-----\s+[A-Za-z0-9+/]"),
    ("login in a URL", rb"\b(?:smb|nfs|davs?|https?|ftps?|sftp)://[^\s/:@\"'<>{}%$\\\x00-\x1f]+:[^\s/@\"'<>{}%$\\\x00-\x1f]+@[\w.-]+"),
    ("token", rb"\bgh[pousr]_[A-Za-z0-9]{36}\b|\bgithub_pat_\w{60,}|\bAKIA[0-9A-Z]{16}\b|\bAIza[0-9A-Za-z_\-]{35}\b"
              rb"|\bsk-(?:ant-)?[A-Za-z0-9_-]{32,}|\bxox[abprs]-[\w-]{20,}|\beyJ[\w-]{20,}\.eyJ[\w-]{20,}\.[\w-]{20,}"),
    ("API key", rb"(?i)(?:api|client|secret|trakt|user)[_-]?(?:key|id|secret|token)['\"]?\s*[:=]\s*['\"][0-9a-f]{32,64}['\"]"),
)]
PACKED = re.compile(r"\.(tar\.\w+|tgz|zip|crate|jar)$")  # inside an archive: a third party's download
FILE_NAMES = re.compile(r"(^|/)(__pycache__|\.artifacts|\.pytest_cache|\.env|\.claude|id_(rsa|ed25519)[^/]*)(/|$)"
                        r"|\.(p12|pfx|jks|keystore|log|pass|orig|rej)$")
# Files that Kodi and its libraries wrote. Their authors' addresses and examples are public already.
UPSTREAM = (r"assets/(python3\.\d+|media|userdata)/|assets/system/(?!lantern/)|assets/privacy-policy\.txt"
            r"|assets/addons/(?!service\.lantern|plugin\.video\.lantern|metadata\.lantern)")
TMDB = r"metadata\.(lantern\.\w+|themoviedb\.org\.python|tvshows\.themoviedb\.org\.python)/|metadata\.generic\.\w+/"
# (kind, file, finding, reason)
ALLOWED = [(kind, re.compile(file), re.compile(text), why) for kind, file, text, why in (
    ("e-mail address", r"", r"noreply@anthropic\.com$", "co-author line of the commits"),
    ("e-mail address", r"", r"@(\w+\.)?example\.(com|org|net)$", "reserved for examples"),
    ("e-mail address", rf"^({UPSTREAM}|lib/)", r"", "authors of Kodi and its libraries"),
    ("e-mail address", r"addons/metadata\.lantern\.\w+/", r"", "translators, copied from Kodi's scrapers"),
    ("e-mail address", r"THIRD-PARTY\.txt$|LICENSES?/|/licen[cs]e\.\w+$|LICENSE\.txt$", r"", "copyright notices"),
    ("private path", r"site-packages/setuptools/", r"^/root/(is|its|old)/|^/home/to/|([/\\]Users[/\\]+|^/home/)trentm", "examples in setuptools"),
    ("private path", r"/_sysconfig_vars_\w+[\w-]*\.json$", r"^/root/\.local$", "Python's default folder for the root account"),
    ("private path", r"libkodi\.so$", r"^/root/ncalrpc_as_system$", "a name inside Samba"),
    ("e-mail address", r"^SHA256SUMS$", r"@(latin\.json|\dx\.png)$", "file names"),
    ("internal host", r"classes\d*\.dex$", r"(kotlinx?|coroutines|android|gson)\..*internal$", "Java package names"),
    ("camera data in a picture", UPSTREAM, r"", "pictures that Kodi ships"),
    ("login in a URL", rf"({UPSTREAM}|lib/)", r"", "examples in upstream files"),
    ("login in a URL", r"^(lantern/)?(tests|tools/tests|addons/[^/]+/tests)/", r"", "made-up logins in tests"),
    ("private key", rf"({UPSTREAM})", r"", "examples in upstream files"),
    ("API key", TMDB, r"", "Team Kodi's scraper keys, public in Kodi's repository, see docs/RELEASING.md"),
    *((kind, r"^kodi/", r"", "Kodi's own tree in the source bundle") for kind in (
        "e-mail address", "private path", "private key", "login in a URL", "API key", "camera data in a picture",
        "internal host", "unexpected file")),
    *((kind, r"(^|/)tools/(privacy_scan|lanternlib/(export|verify)|tests/test_\w+)\.py$", r"", "the search patterns and their tests")
      for kind in ("session link", "internal host", "private path", "token", "private key", "login in a URL")),
    ("e-mail address", r"(^|/)tools/tests/", r"@(mail|nas)\.test$", "made-up addresses in tests"),
    ("login in a URL", r"(^|/)docs/research/", r"^smb://user:pass@", "examples"),
    ("unexpected file", UPSTREAM, r"__pycache__", "Python modules shipped compiled"),
)]
SHOWN = 5


def reason(kind, name, text):
    for allowed, file, pattern, why in ALLOWED:
        if allowed == kind and file.search(name) and pattern.search(text):
            return why
    return None


def scan_bytes(name, data, words=()):
    """Yield (kind, file, text) for one file."""
    versions = [data]
    if data[:2] in (b"\xff\xfe", b"\x03\x00"):  # UTF-16 text and Android's binary XML
        versions.append(data.replace(b"\0", b""))
    for kind, pattern in [*RULES, *(("private word", word) for word in words)]:
        for found in {f.group(0): f for version in versions for f in pattern.finditer(version)}:
            yield kind, name, found.decode("utf-8", "replace")
    if data[:3] == b"\xff\xd8\xff" and b"Exif\0\0" in data[:4096]:
        yield "camera data in a picture", name, "Exif"


def members(path):
    """Yield (name, bytes) of a folder, zip or tar archive."""
    if path.is_dir():
        for file in sorted(path.rglob("*")):
            relative = file.relative_to(path)
            if file.is_file() and ".git" not in relative.parts:
                yield relative.as_posix(), file.read_bytes()
    elif zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as archive:
            for info in archive.infolist():
                if not info.is_dir():
                    yield info.filename, archive.read(info)
    elif tarfile.is_tarfile(path):
        with tarfile.open(path) as archive:
            for member in archive:
                if member.isfile():  # the first folder is the archive's own name
                    yield member.name.split("/", 1)[-1], archive.extractfile(member).read()
    else:
        yield path.name, path.read_bytes()


def history(path):
    """Yield (name, bytes) for the authors, messages and changes of every commit."""
    def git(*args):
        return subprocess.run(["git", "-C", str(path), *args], check=True, capture_output=True).stdout
    for commit in git("rev-list", "--all", "--", ".").decode().split():
        yield f"commit {commit[:10]}", git("show", "--no-color", "--format=%an <%ae>%n%cn <%ce>%n%B", commit, "--", ".")


def scan(paths, words=(), with_history=False):
    """[(where, kind, file, text, reason or None)]"""
    out = []
    for path in map(Path, paths):
        sources = [members(path)] + ([history(path)] if with_history and path.is_dir() else [])
        for source in sources:
            for name, data in source:
                found = [] if PACKED.search(name) and not path.is_dir() else list(scan_bytes(name, data, words))
                if FILE_NAMES.search(name):
                    found.append(("unexpected file", name, name))
                out += [(str(path), *item, reason(*item)) for item in found]
    return out


def report(found, verbose=False, log=print):
    """Print a summary, return the number of real findings."""
    for title, wanted in (("allowed", True), ("FOUND", False)):
        groups = {}
        for where, kind, name, text, why in found:
            if bool(why) == wanted:
                groups.setdefault((where, kind, why), []).append((name, text))
        for (where, kind, why), items in sorted(groups.items(), key=lambda g: str(g[0])):
            log(f"{title}: {where}: {kind}, {len(items)} in {len({n for n, _ in items})} files" + (f" ({why})" if why else ""))
            lines = Counter(f"{name}: {text[:120]}" for name, text in items)
            limit = len(lines) if verbose else 0 if wanted else SHOWN * 4
            for line, count in lines.most_common(limit):
                log(f"    {line}" + (f"  x{count}" if count > 1 else ""))
            if not wanted and len(lines) > limit:
                log(f"    and {len(lines) - limit} more, see --verbose")
    real = sum(1 for item in found if not item[4])
    log(f"{real} findings, {len(found) - real} allowed")
    return real


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("paths", nargs="+", metavar="PATH")
    parser.add_argument("--word", action="append", default=[], metavar="REGEX", help="a name or host that must not appear")
    parser.add_argument("--history", action="store_true", help="also scan the git history of each folder")
    parser.add_argument("--verbose", action="store_true", help="list everything, including what is allowed")
    args = parser.parse_args(argv)
    for path in args.paths:
        if not Path(path).exists():
            parser.error(f"no such file or folder: {path}")
    return 1 if report(scan(args.paths, [re.compile(w.encode()) for w in args.word], args.history), args.verbose) else 0


if __name__ == "__main__":
    sys.exit(main())

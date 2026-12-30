"""Collects the copyright notices of everything linked into the app, from the archives of a build.

Most of the libraries have licences that ask for their notice to go with the binary. The result is
committed, because repacking and tests should not need the archives.
"""

import hashlib
import re
import tarfile
import zipfile

from . import bundle, maven
from .config import ROOT, LanternError, cache_dir

OUT = ROOT / "LICENSES/THIRD-PARTY.txt"
# Programs that run during the build and leave nothing in the app.
BUILD_TOOLS = {"autoconf", "autoconf-archive", "automake", "bison", "cargo-c", "cmake", "gettext", "libtool", "m4",
               "meson", "nasm", "ninja", "Parse-Yapp", "pkg-config", "rustup", "swig", "heimdal"}
# Archives named after a version or commit only: what they hold.
NAMES = {"11.0.0": "tinyxml2-11.0.0", "ffac75b4da35669615c878bd3964bbb40cc101c3":
         "libandroidjni-ffac75b4da35669615c878bd3964bbb40cc101c3"}
LICENCE = re.compile(r"(licen[cs]e|copying|copyright|notice|authors\.ipl)[^/]*$", re.I)
CODE = re.compile(r"\.(c|h|cc|cpp|py|pyi|rs|go|sh|pl|m4|cmake|js|png|svg|toml|yml|yaml|json|in|am|spec)$", re.I)
FOLDERS = re.compile(r"^(licen[cs]es?|copying|LICENSES|legal)$", re.I)


def _texts(path):
    """[(name, text)] of the licence files at the top of an archive or in a licence folder there."""
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as archive:
            return [(n, archive.read(n).decode("utf-8", "replace")) for n in archive.namelist()
                    if LICENCE.search(n) and not CODE.search(n) and not n.endswith((".class", "/"))]
    out = []
    with tarfile.open(path) as archive:
        for member in archive:
            parts = member.name.removeprefix("./").split("/")[1:]
            top = len(parts) == 1 and LICENCE.search(parts[0])
            folder = len(parts) == 2 and FOLDERS.match(parts[0])
            if member.isfile() and (top or folder) and not CODE.search(member.name):
                out.append(("/".join(parts), archive.extractfile(member).read().decode("utf-8", "replace")))
    return out


def title(path):
    name = re.sub(r"\.(tar\.\w+|tgz|zip|crate|jar|aar)$", "", path.name)
    return NAMES.get(name, name)


def is_tool(path):
    return re.sub(r"-v?\d.*$", "", title(path)) in BUILD_TOOLS


def write(cfg, tarballs, build, log=print):
    listed = list({title(p): p for p in bundle.tarballs_of(tarballs) if not is_tool(p)}.values())
    listed += bundle.addon_tarballs(cfg, build)
    crates = bundle.crates(bundle.tarballs_of(tarballs), build)
    sections, texts, bare = [], {}, []
    for path in [*listed, *crates]:
        found = _texts(path)
        if not found:
            bare.append(title(path))
        marks = []
        for name, text in sorted(found):
            text = "\n".join(line.rstrip() for line in text.replace("\r", "").replace("\f", "").split("\n")).strip()
            digest = hashlib.sha256(text.encode()).hexdigest()
            texts.setdefault(digest, [len(texts) + 1, [], text])[1].append(f"{title(path)}: {name}")
            marks.append(f"[{texts[digest][0]}]")
        sections.append(f"{title(path)}  {' '.join(marks) or 'no separate licence file, see its sources'}")
    java = [title(cache_dir() / a["path"].rsplit("/", 1)[1]) for a in maven.artifacts()]
    head = f"""Third-party software in {cfg['app']['name']}

Made by `tools/lantern notices` from the archives of a source build. Numbers refer to the texts below. The texts are
unchanged except for spaces at line ends. Kodi's own tree holds more: LICENSES/README.md there lists what is in it.
The sources of everything here are in the source bundle published next to the app.

Native libraries, and the Rust crates locked by libdovi (some of them only for its tests):

""" + "\n".join(sections) + "\n\nJava libraries, all under the Apache License 2.0, in the text of the same name below:\n\n" + "\n".join(java)
    if not any("Apache License" in t and "Version 2.0" in t for _, _, t in texts.values()):
        raise LanternError("no Apache License 2.0 text among the notices")
    body = "".join(f"\n\n{'=' * 78}\n[{number}] {', '.join(users)}\n{'=' * 78}\n\n{text}"
                   for number, users, text in texts.values())
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(head + body + "\n", "utf-8")
    log(f"{OUT}: {len(sections)} archives, {len(texts)} texts, {OUT.stat().st_size} bytes")
    log("without a licence file: " + ", ".join(bare))
    return OUT

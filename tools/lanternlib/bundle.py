"""Collects the complete corresponding source of a source build (GPLv2 section 3, GPLv3 section 6).

The archive holds the patched Kodi tree, this repository as published, every tarball the build
downloaded, the Rust crates inside libdovi and the sources of the Java libraries, with their hashes.
"""

import gzip
import hashlib
import io
import re
import tarfile
import urllib.error
from pathlib import Path

from . import export, maven, tree
from .config import LanternError, run, source_epoch
from .fetch import open_url

LIBDOVI = "libdovi-"  # its crates are linked into libkodi.so, cargo fetches them outside tarballs


README = """Complete source of {name}, made by `tools/lantern source-bundle`.

lantern/        our repository: add-ons, patches, build tool. Start with lantern/docs/BUILDING.md
kodi/           Kodi {tag}, commit {commit}, with the patches of lantern/distro/patches applied
tarballs/       the libraries as downloaded; Kodi's tools/depends holds the patches it applies to them
binary-addons/  native add-ons
crates/         Rust libraries that libdovi uses
java/           sources of the Java libraries; the build uses the binaries pinned in lantern/distro/java-deps.lock.json

To build: copy tarballs/ to WORK/tarballs and run lantern/tools/lantern source --abi ABI --work WORK. It fetches the unchanged
Kodi tag from {repo} and applies the patches, which gives the tree in kodi/. It checks every download. The Rust and
Java files are fetched again from their public addresses. You also need the Android SDK and NDK named in BUILDING.md.
SHA256SUMS lists the hash of every file.
"""


def tarballs_of(directory):
    """Downloaded archives, without lock files, checksums and pip's cache of build tools."""
    return sorted(p for p in Path(directory).iterdir()
                  if p.is_file() and re.search(r"\.(tar\.\w+|tgz|zip)$", p.name))


def crates(tarballs, build):
    """The .crate files named in libdovi's lock file, checked against it."""
    libdovi = [p for p in tarballs if p.name.startswith(LIBDOVI)]
    if len(libdovi) != 1:
        raise LanternError("expected one libdovi tarball")
    with tarfile.open(libdovi[0]) as archive:
        name = next(n for n in archive.getnames() if n.endswith("/dolby_vision/Cargo.lock"))
        lock = archive.extractfile(name).read().decode("utf-8")
    found = {p.name: p for p in Path(build).glob("depends/*/.cargo/registry/cache/*/*.crate")}
    out = []
    for name, version, checksum in re.findall(
            r'name = "([^"]+)"\nversion = "([^"]+)"\nsource = "[^"]+"\nchecksum = "([0-9a-f]{64})"',
            lock):
        path = found.get(f"{name}-{version}.crate")
        if not path or hashlib.sha256(path.read_bytes()).hexdigest() != checksum:
            raise LanternError(f"crate {name}-{version} is missing from {build}/depends or is not the locked one")
        out.append(path)
    return out


def addon_tarballs(cfg, build):
    """The pinned sources of the binary add-ons, which Kodi downloads outside tarballs."""
    out = []
    for name, where in cfg["source"]["binary_addons"].items():
        commit = where.split()[-1]
        found = sorted(Path(build).glob(
            f"xbmc/tools/depends/target/binary-addons/*/build/download/{name}-{commit}.tar.gz"))
        if not found:
            raise LanternError(f"the source of {name} at {commit} is not in {build}")
        out.append(found[0])
    return out


def java_sources(log):
    """[(file name, bytes)] of the source jars. A library may publish none, so say which."""
    out = []
    for item in maven.artifacts():
        path = re.sub(r"\.(aar|jar)$", "-sources.jar", item["path"])
        try:
            with open_url(f"{item['repo']}/{path}") as response:
                out.append((path.rsplit("/", 1)[1], response.read()))
        except urllib.error.HTTPError as exc:
            if exc.code != 404:
                raise
            log(f"no source jar published: {item['path']}")
    return out


def build(cfg, tarballs, build_dir, out, log=print):
    """tarballs is <work>/tarballs of a finished build, build_dir its <work>/<abi>."""
    epoch, found = source_epoch(cfg), tarballs_of(tarballs)
    if not found:
        raise LanternError(f"no tarballs in {tarballs}, run a source build first")
    if not str(out).endswith(".tar.gz"):
        raise LanternError("the source bundle must be named *.tar.gz")
    rust, addons, java = crates(found, build_dir), addon_tarballs(cfg, build_dir), java_sources(log)
    ours = export.files()
    src, _ = tree.patched(cfg, log)
    prefix = f"{cfg['app']['name'].lower()}-source"
    out, sums = Path(out), []
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "wb") as raw, gzip.GzipFile("", "wb", 6, raw, epoch) as packed, \
            tarfile.open(fileobj=packed, mode="w", format=tarfile.PAX_FORMAT) as archive:
        def add(name, data, mode=0o644):
            info = tarfile.TarInfo(f"{prefix}/{name}")
            info.size, info.mtime, info.mode = len(data), epoch, mode
            archive.addfile(info, io.BytesIO(data))
            sums.append(f"{hashlib.sha256(data).hexdigest()}  {name}\n")

        add("README.txt", README.format(name=cfg["app"]["name"], **cfg["kodi"]).encode())
        for name, data, mode in ours:
            add(f"lantern/{name}", data, mode)
        for name in filter(None, run(["git", "-C", src, "ls-files", "-z"]).split("\0")):
            path = src / name
            if path.is_symlink():
                info = tarfile.TarInfo(f"{prefix}/kodi/{name}")
                info.type, info.linkname, info.mtime = tarfile.SYMTYPE, str(path.readlink()), epoch
                archive.addfile(info)
            elif path.is_file():
                add(f"kodi/{name}", path.read_bytes(), 0o755 if path.stat().st_mode & 0o100 else 0o644)
        for folder, paths in (("tarballs", found), ("binary-addons", addons), ("crates", rust)):
            for path in paths:
                add(f"{folder}/{path.name}", path.read_bytes())
        for name, data in java:
            add(f"java/{name}", data)
        add("SHA256SUMS", "".join(sums).encode())
    log(f"{out}: {out.stat().st_size} bytes, Kodi {cfg['kodi']['tag']} with patches, {len(found)} "
        f"tarballs, {len(addons)} binary add-ons, {len(rust)} crates, {len(java)} Java source jars")
    return out

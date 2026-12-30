#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Refresh the pinned Lantern 0.1.0 complete source for an asset-only build."""

import argparse
import gzip
import hashlib
import io
import json
import sys
import tarfile
from pathlib import Path

from lanternlib import export, vendor
from lanternlib.config import LanternError, source_epoch

BASE = "11cce8fd612af98b9ac08aa45b493b3817c2ea0a0717850cece7808bdd66bcb7"
ROOT = "lantern-source/"
CONFIG = "distro/distro.json"
LOCK = "distro/addons/lock.json"


def current():
    files = {name: (data, mode) for name, data, mode in export.files()}
    for addon, pin in json.loads(files[LOCK][0]).items():
        name = f"distro/addons/{addon}-{pin['version']}.zip"
        data = vendor.archive_path(addon, pin).read_bytes()
        if hashlib.sha256(data).hexdigest() != pin["sha256"]:
            raise LanternError(f"wrong SHA-256 for {name}")
        files[name] = data, 0o644
    return files


def check_inputs(old, new):
    # Fail closed on changes outside the overlay, its helpers and documentation.
    allowed = ("addons/", "distro/overlay/", "distro/addons/", "distro/release/", "docs/",
               "tests/", "tools/tests/", "tools/lanternlib/lantern_")
    extras = {CONFIG, ".gitignore", "NOTICE", "README.md", "tools/refresh_source.py", "tools/refresh_apk.py",
              "tools/lanternlib/overlay.py", "tools/lanternlib/playback.py", "tools/lanternlib/vendor.py"}
    for key in sorted(old.keys() | new.keys()):
        if key not in extras and not key.startswith(allowed) and old.get(key) != new.get(key):
            raise LanternError(f"native or build input changed: {key}. Make a full source bundle")
    def native(files):
        cfg = json.loads(files[CONFIG][0])
        cfg["app"].pop("revision")
        cfg.pop("require_addons")
        return cfg
    if native(old) != native(new):
        raise LanternError("native or build configuration changed. Make a full source bundle")


def sums(hashes):
    return "".join(f"{digest}  {name}\n" for name, digest in hashes.items()).encode()


def inspect_archive(path, copy=None):
    """Check the complete manifest and retain link targets and file modes for comparison."""
    hashes, links, modes, repo = {}, {}, {}, {}
    manifest = None
    with gzip.open(path, "rb") as raw, tarfile.open(fileobj=raw, mode="r:") as archive:
        for member in archive:
            name = member.name.removeprefix(ROOT)
            if name == member.name or name in modes or {"..", "", "."}.intersection(name.split("/")):
                raise LanternError(f"unexpected member {member.name}")
            modes[name] = member.mode
            if member.issym() and name.startswith("kodi/"):
                links[name] = member.linkname
                if copy:
                    copy.addfile(member)
                continue
            if not member.isfile():
                raise LanternError(f"unexpected type for {name}")
            data = archive.extractfile(member).read()
            if name == "SHA256SUMS":
                manifest = data
                continue
            hashes[name] = hashlib.sha256(data).hexdigest()
            if name.startswith("lantern/"):
                repo[name.removeprefix("lantern/")] = data, member.mode
            elif copy:
                copy.addfile(member, io.BytesIO(data))
        raw.read()  # Check gzip trailer too.
    if manifest != sums(hashes):
        raise LanternError("SHA256SUMS does not match archive contents")
    return hashes, links, modes, repo


def refresh(src, out):
    with src.open("rb") as raw:
        digest = hashlib.sha256()
        for chunk in iter(lambda: raw.read(1024 * 1024), b""):
            digest.update(chunk)
    if digest.hexdigest() != BASE:
        raise LanternError("expected the original Lantern 0.1.0 source archive")
    repo = current()
    epoch = source_epoch(json.loads(repo[CONFIG][0]))
    stream = out.open("xb")
    try:
        with stream, gzip.GzipFile("", "wb", 1, stream, epoch) as packed, \
                tarfile.open(fileobj=packed, mode="w", format=tarfile.PAX_FORMAT) as dest:
            old_hashes, links, old_modes, old_repo = inspect_archive(src, dest)
            check_inputs(old_repo, repo)
            hashes = {k: v for k, v in old_hashes.items() if not k.startswith("lantern/")}
            modes = {k: v for k, v in old_modes.items() if not k.startswith("lantern/")}

            def write(name, data, mode):
                info = tarfile.TarInfo(ROOT + name)
                info.mode, info.size, info.mtime = mode, len(data), epoch
                dest.addfile(info, io.BytesIO(data))
                modes[name] = mode

            for name, (data, mode) in sorted(repo.items()):
                write("lantern/" + name, data, mode)
                hashes["lantern/" + name] = hashlib.sha256(data).hexdigest()
            write("SHA256SUMS", sums(hashes), 0o644)
        if inspect_archive(out) != (hashes, links, modes, repo):
            raise LanternError("post-write check failed")
    except BaseException:
        out.unlink(missing_ok=True)
        raise
    print(f"{out}: verified {len(hashes)} file hashes and {len(links)} links, {len(repo)} Lantern files")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    try:
        refresh(args.base, args.out)
    except (LanternError, OSError, tarfile.TarError) as error:
        sys.exit(str(error))

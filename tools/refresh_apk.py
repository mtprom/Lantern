#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Build Lantern 0.2 from the unchanged native components of the verified 0.1 release."""
import argparse
import os
import struct
import sys
import tempfile
import zipfile
from pathlib import Path

from lanternlib import apkzip, config, overlay, signing, verify

BASE = "0071556d9fe5cacac373351a18aa664ede80a167a4700b680c750a59262830ca"
OLD_CODE = 219090201


def revision(data, cfg):
    # This applies only to the exact compiled manifest pinned by BASE.
    old = struct.pack("<I", OLD_CODE)
    new = config.version_code(cfg, OLD_CODE // 100)
    if data.count(old) != 1 or new <= OLD_CODE:
        raise config.LanternError("unexpected manifest or non-increasing revision")
    return data.replace(old, struct.pack("<I", new))


def assemble(src, dst, cfg):
    if config.sha256_file(src) != BASE:
        raise config.LanternError("expected the original Lantern v0.1.0 universal APK")
    with zipfile.ZipFile(src) as archive:
        names = {n[7:] for n in archive.namelist() if n.startswith("assets/")}
        files, removed = overlay.build(cfg, lambda name: archive.read("assets/" + name), names)
        manifest = revision(archive.read("AndroidManifest.xml"), cfg)
    entries = [apkzip.Entry.from_bytes("assets/" + name, data) for name, data in files.items()]
    entries.append(apkzip.Entry.from_bytes("AndroidManifest.xml", manifest))
    replaced = {entry.name for entry in entries} | {"assets/" + name for name in removed}

    def keep(name):
        return name not in replaced and not name.startswith("META-INF/")

    entries.extend(apkzip.read_raw(src, keep))
    apkzip.write(dst, entries)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--release", action="store_true", help="require the original release signature")
    args = parser.parse_args()
    cfg = config.load()
    sdk = config.Sdk(cfg)
    if args.out.exists() or args.out.is_symlink():
        raise config.LanternError("choose an unused output path")
    if args.release != bool(os.environ.get("LANTERN_KEYSTORE")):
        raise config.LanternError("--release and LANTERN_KEYSTORE must be used together")
    if os.environ.get("LANTERN_TEST_JSONRPC"):
        raise config.LanternError("unset LANTERN_TEST_JSONRPC for candidate builds")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.out.parent) as folder:
        unsigned, signed = (Path(folder) / name for name in ("unsigned.apk", "lantern.apk"))
        assemble(args.base, unsigned, cfg)
        signing.sign(sdk, unsigned, signed)
        if not verify.report(verify.verify(cfg, signed, release=args.release)):
            raise config.LanternError("APK verification failed")
        signed.rename(args.out)


if __name__ == "__main__":
    try:
        main()
    except (config.LanternError, OSError) as exc:
        sys.exit(str(exc))

#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Writes the public snapshot of this repository into an empty folder.

Usage: tools/export_release.py FOLDER [--ref HEAD] [--allow-dirty]

FOLDER may already hold a .git folder and nothing else that would survive: other files are refused.
What is left out and rewritten is listed in tools/lanternlib/export.py.
"""

import argparse
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from lanternlib import export  # noqa: E402
from lanternlib.config import LanternError  # noqa: E402


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("folder", type=Path)
    parser.add_argument("--ref", default="HEAD", help="commit to export, default HEAD")
    parser.add_argument("--allow-dirty", action="store_true", help="ignore uncommitted changes, which are not exported")
    args = parser.parse_args(argv)
    if args.folder.exists() and any(p.name != ".git" for p in args.folder.iterdir()):
        print(f"{args.folder} is not empty", file=sys.stderr)
        return 1
    try:
        listed = export.files(ref=args.ref, allow_dirty=args.allow_dirty)
    except LanternError as exc:
        print(exc, file=sys.stderr)
        return 1
    for name, data, mode in listed:
        path = args.folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        path.chmod(mode)
    for line in export.dangling(listed):
        print(f"warning: mentions a file that is not published: {line}")
    print(f"{len(listed)} files in {args.folder}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

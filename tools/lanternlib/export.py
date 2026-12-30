"""The public view of this repository: committed files, without internal notes and build traces.

Used for the published snapshot and for the source bundle, so both hold the same files. In a clone of
the public repository nothing is left out and no rule matches.
"""

import fnmatch
import io
import os
import re
import subprocess
import tarfile

from .config import ROOT, LanternError, run

INTERNAL = ("docs/HANDOFF.md", "docs/AGENT_GUIDE.md", "docs/ASSUMPTIONS.md", "docs/BACKLOG.md",
            "docs/reviews/*", "docs/research/licensing.md", "*/__pycache__/*", "*.pyc")
# (files, pattern, replacement). Only for paths and trailers, never to hide a secret.
REWRITES = [
    ("distro/patches/*.patch", r"(?m)^Claude-Session: .*\n", ""),
    ("docs/*", r"/home/user/ref/xbmc22", "/path/to/kodi"),
    ("android/*", r"/home/user/ref/xbmc22", "/path/to/kodi"),
    ("docs/*", r"/home/user/build", "/path/to/build"),
    ("ci/build.yml", r"Lantern \(Kodi prototype\)", "Lantern"),
    ("docs/research/*.md", r"`licensing\.md`", "`../RELEASING.md`"),
    ("ci/build.yml", r"branches: \[prototype/kodi\]", "branches: [main]"),
    ("ci/build.yml", r"\[prototypes/kodi/\*\*\]", "['**']"),
    ("ci/build.yml", r"working-directory: prototypes/kodi\b", "working-directory: ."),
    ("ci/build.yml", r"prototypes/kodi/", ""),
]
SKIP = {".git", "__pycache__", ".pytest_cache", ".artifacts", "out"}


def is_internal(name):
    return any(fnmatch.fnmatchcase(name, pattern) for pattern in INTERNAL)


def rewrite(name, data):
    for files, pattern, new in REWRITES:
        if fnmatch.fnmatchcase(name, files):
            try:
                data = re.sub(pattern, new, data.decode("utf-8")).encode("utf-8")
            except UnicodeDecodeError:
                break
    return data


def _committed(root, ref, allow_dirty):
    """From git. What an APK packs but git does not have would be missing from the source."""
    changed = run(["git", "-C", root, "status", "--porcelain", "--", "."]).splitlines()
    if changed and not allow_dirty:
        raise LanternError("uncommitted files, commit or remove them first:\n  " + "\n  ".join(changed[:20]))
    data = subprocess.run(["git", "archive", "--format=tar", ref, "."], cwd=root, check=True,
                          capture_output=True).stdout
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        for member in archive:
            if member.issym():
                raise LanternError(f"symlink in the repository: {member.name}")
            if member.isfile():
                yield (os.path.normpath(member.name), archive.extractfile(member).read(),
                       0o755 if member.mode & 0o100 else 0o644)


def _unpacked(root):
    for path in sorted(root.rglob("*")):
        name = path.relative_to(root)
        if path.is_file() and not SKIP & set(name.parts):
            yield name.as_posix(), path.read_bytes(), 0o755 if path.stat().st_mode & 0o100 else 0o644


def files(root=ROOT, ref="HEAD", allow_dirty=False):
    """[(name, bytes, mode)] of the public files."""
    inside = any((parent / ".git").exists() for parent in (root, *root.parents))
    source = _committed(root, ref, allow_dirty) if inside else _unpacked(root)
    return [(name, rewrite(name, data), mode) for name, data, mode in source if not is_internal(name)]


def dangling(listed):
    """Mentions of a left-out document in the published ones, as "file: name"."""
    names = [pattern.rsplit("/", 1)[1] for pattern in INTERNAL if pattern.endswith(".md")]
    pattern = re.compile(rb"\b(" + "|".join(names).encode() + rb")|\breviews/")
    return sorted({f"{name}: {found.group(0).decode()}" for name, data, _ in listed
                   if name.endswith(".md") for found in pattern.finditer(data)})

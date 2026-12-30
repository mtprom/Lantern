"""A patched Kodi source tree at the pinned commit."""

import hashlib
import os
import shutil
from pathlib import Path

from .config import DISTRO, LanternError, cache_dir, parse_version_txt, run


def patches():
    return sorted((DISTRO / "patches").glob("[0-9][0-9][0-9][0-9]-*.patch"))


def patched_paths(patch_files):
    """Paths the series touches, from git's own parser."""
    paths = set()
    for patch in patch_files:
        # Inside a repository's subdirectory git apply silently skips paths outside it.
        for line in run(["git", "apply", "--numstat", "-z", patch], cwd="/").split("\0"):
            if line.strip():
                paths.add(line.split("\t")[-1])
    return paths


def checkout(cfg, dest, log=print):
    """Clone the tag into dest and check that it is the pinned commit."""
    dest = Path(dest)
    kodi = cfg["kodi"]
    # LANTERN_KODI_GIT lets a build machine use a local clone. The commit check still applies.
    repo = os.environ.get("LANTERN_KODI_GIT") or kodi["repo"]
    if Path(repo).is_dir():
        repo = Path(repo).resolve().as_uri()
    log(f"cloning {kodi['tag']} from {repo}")
    run(["git", "-c", "advice.detachedHead=false", "clone", "--quiet", "--depth", "1",
         "--branch", kodi["tag"], repo, dest])
    head = run(["git", "-C", dest, "rev-parse", "HEAD"]).strip()
    if head != kodi["commit"]:
        shutil.rmtree(dest)
        raise LanternError(f"{kodi['tag']} is {head}, pinned {kodi['commit']}")
    return dest


def apply_series(dest, series, log=print):
    for patch in series:
        log(f"applying {patch.name}")
        run(["git", "-C", dest, "apply", "--index", "--whitespace=nowarn", patch])


def patched(cfg, log=print):
    """Cached tree for repack, keyed by commit and patch contents."""
    series = patches()
    digest = hashlib.sha256(cfg["kodi"]["commit"].encode())
    for patch in series:
        digest.update(patch.name.encode() + b"\0" + patch.read_bytes())
    dest = cache_dir() / "src" / digest.hexdigest()[:16]
    if not dest.exists():
        work = dest.with_name(dest.name + f".{os.getpid()}.tmp")
        shutil.rmtree(work, ignore_errors=True)
        work.parent.mkdir(parents=True, exist_ok=True)
        try:
            checkout(cfg, work, log)
            apply_series(work, series, log)
            work.rename(dest)
            # A tree is 180 MB and every patch edit makes a new one.
            old = sorted((p for p in dest.parent.iterdir() if not p.name.endswith(".tmp")),
                         key=lambda p: p.stat().st_mtime, reverse=True)[4:]
            for stale in old:
                shutil.rmtree(stale, ignore_errors=True)
        finally:
            shutil.rmtree(work, ignore_errors=True)
    return dest, series


def version(tree):
    return parse_version_txt((Path(tree) / "version.txt").read_text("utf-8"))

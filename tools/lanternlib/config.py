"""Paths, distro.json and small helpers shared by every subcommand."""

import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DISTRO = ROOT / "distro"


class LanternError(Exception):
    """An expected failure that is reported without a traceback."""


def cache_dir():
    base = os.environ.get("LANTERN_CACHE") or os.path.join(
        os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "lantern")
    path = Path(base)
    path.mkdir(parents=True, exist_ok=True)
    return path


def load(path=None):
    """Read and validate distro.json."""
    path = Path(path or DISTRO / "distro.json")
    try:
        cfg = json.loads(path.read_text("utf-8"))
        app, kodi = cfg["app"], cfg["kodi"]
        if not re.fullmatch(r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+", app["id"]):
            raise LanternError(f"app.id is not a valid application id: {app['id']}")
        # APP_NAME becomes a library name, a directory and a CMake token.
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9]*", app["name"]):
            raise LanternError(f"app.name must be one alphanumeric word: {app['name']}")
        if not 0 <= int(app["revision"]) <= 99:
            raise LanternError("app.revision must be between 0 and 99")
        if not re.fullmatch(r"[0-9a-f]{40}", kodi["commit"]):
            raise LanternError("kodi.commit must be a full commit hash")
        if not re.fullmatch(r"([0-9a-f]{32})?", cfg.get("tmdb_api_key", "")):
            raise LanternError("tmdb_api_key must be empty or a TMDB v3 API key, 32 hexadecimal digits")
        for abi, apk in cfg["official_apks"].items():
            if not re.fullmatch(r"[0-9a-f]{64}", apk["sha256"]):
                raise LanternError(f"official_apks.{abi}.sha256 is not a SHA-256")
    except (KeyError, TypeError, ValueError) as exc:
        raise LanternError(f"{path}: {type(exc).__name__}: {exc}") from exc
    return cfg


def source_epoch(cfg):
    """SOURCE_DATE_EPOCH if the caller set one, else the Kodi commit time."""
    return int(os.environ.get("SOURCE_DATE_EPOCH") or cfg["kodi"]["commit_time"])


def version_code(cfg, kodi_code):
    """Kodi's code with two digits of our own, so our updates stay monotonic."""
    code = kodi_code * 100 + int(cfg["app"]["revision"])
    if code > 2100000000:
        raise LanternError(f"version code {code} is above the Play limit")
    return code


def parse_version_txt(text):
    out = {}
    for line in text.splitlines():
        key, _, value = line.partition(" ")
        if key and value:
            out[key] = value.strip()
    return out


def kodi_version(version):
    """(versionName, versionCode) as cmake/scripts/android/Install.cmake computes them."""
    name = f"{version['VERSION_MAJOR']}.{version['VERSION_MINOR']}"
    if version.get("VERSION_TAG"):
        name += f"-{version['VERSION_TAG']}"
    major, minor, patch = (int(x) for x in version["VERSION_CODE"].split("."))
    return name, (major * 100 + minor) * 1000 + patch


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def run(cmd, **kwargs):
    """Run a command, returning stdout. Raises LanternError with the tail of the output."""
    cmd = [str(c) for c in cmd]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, errors="replace", **kwargs)
    if proc.returncode:
        tail = "\n".join((proc.stdout + proc.stderr).splitlines()[-40:])
        raise LanternError(f"{Path(cmd[0]).name} failed ({proc.returncode}):\n{tail}")
    return proc.stdout


class Sdk:
    """Locates pinned Android SDK tools."""

    def __init__(self, cfg, root=None):
        android = cfg["android"]
        self.root = Path(root or os.environ.get("ANDROID_HOME")
                         or os.environ.get("ANDROID_SDK_ROOT") or "/opt/android-sdk")
        self.tools = self.root / "build-tools" / android["build_tools"]
        self.jar = self.root / "platforms" / android["platform"] / "android.jar"
        self.ndk = self.root / "ndk" / android["ndk"]

    def tool(self, name):
        path = self.tools / name
        if not path.exists():
            raise LanternError(f"missing Android build tool: {path}")
        return path

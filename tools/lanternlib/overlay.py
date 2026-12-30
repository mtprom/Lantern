"""Builds the set of files laid over Kodi's asset root (assets/ in the APK, special://xbmc on the TV).

Both back ends call `build`: repack merges the result into the zip, the source build applies it to
the staged asset directory through `apply_to_dir`.
"""

import fnmatch
import json
import os
import re
import struct
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from . import scrapers, vendor
from .config import DISTRO, ROOT, LanternError

MANIFEST = "system/addon-manifest.xml"
PROFILE = "system/lantern/profile.json"
STRINGS = "addons/resource.language.en_gb/resources/strings.po"
CREDIT_ID = "12397"  # "Kodi is brought to you with love from ...", on the system information page
# Path in the assets: file in the repository.
LICENCES = {
    "licenses/NOTICE.txt": "NOTICE",
    "licenses/GPL-3.0.txt": "LICENSE",
    "licenses/GPL-2.0.txt": "LICENSES/GPL-2.0-or-later.txt",
    "licenses/THIRD-PARTY.txt": "LICENSES/THIRD-PARTY.txt",
}
SKIP_DIRS = {"__pycache__", "tests", ".git", ".pytest_cache"}
SKIP_SUFFIXES = (".pyc", ".pyo", ".orig", ".rej", ".swp", "~")
TEMPLATE_SUFFIXES = (".xml",)


def walk(root):
    """Yield (relative posix path, Path) for the files worth shipping, sorted."""
    root = Path(root)
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if any(part in SKIP_DIRS or part.startswith(".") for part in relative.parts):
            continue
        if path.name.endswith(SKIP_SUFFIXES):
            continue
        if path.is_symlink():
            raise LanternError(f"symlink in shipped files: {path}")
        if path.is_file():
            yield relative.as_posix(), path


def substitute(text, cfg):
    values = {"APP_NAME": cfg["app"]["name"], "APP_PACKAGE": cfg["app"]["id"],
              "COMPANY_NAME": cfg["app"]["company"],
              # Emulator tests drive Kodi over TCP. `verify` refuses such a build.
              "TEST_JSONRPC": "true" if os.environ.get("LANTERN_TEST_JSONRPC") == "1" else "false"}
    return re.sub(r"@([A-Z_]+)@", lambda m: values.get(m.group(1), m.group(0)), text)


def addon_id(directory):
    try:
        root = ET.parse(Path(directory) / "addon.xml").getroot()
    except (OSError, ET.ParseError) as exc:
        raise LanternError(f"{directory}: unusable addon.xml: {exc}") from exc
    if root.tag != "addon" or root.get("id") != Path(directory).name:
        raise LanternError(f"{directory}: add-on id {root.get('id')!r} must match its directory")
    return root.get("id")


def patch_manifest(text, add, remove):
    """Edit addon-manifest.xml. Kodi enables the add-ons listed there on first start."""
    for name in remove:
        text = re.sub(rf"[ \t]*<addon[^>]*>\s*{re.escape(name)}\s*</addon>[ \t]*\r?\n?", "", text)
    lines = "".join(f"  <addon>{name}</addon>\n" for name in add
                    if not re.search(rf"<addon>\s*{re.escape(name)}\s*</addon>", text))
    if "</addons>" not in text:
        raise LanternError("addon-manifest.xml has no </addons>")
    text = text.replace("</addons>", lines + "</addons>")
    ET.fromstring(text)
    return text


def check_profile(data, addon_root):
    """Validate a baked profile with the add-on's own parser, so the TV cannot disagree."""
    try:
        json.loads(data)
    except ValueError as exc:
        raise LanternError(f"baked profile is not JSON: {exc}") from exc
    lib = Path(addon_root) / "service.lantern.setup/resources/lib"
    if not (lib / "lantern/profile.py").exists():
        raise LanternError("cannot validate the baked profile: the setup add-on is missing")
    sys.path.insert(0, str(lib))
    try:
        from lantern import profile  # pylint: disable=import-outside-toplevel
        profile.parse(data)
    except Exception as exc:
        raise LanternError(f"baked profile rejected: {type(exc).__name__}: {exc}") from exc
    finally:
        sys.path.remove(str(lib))


def rebrand_strings(text, cfg):
    """Put our name in Kodi's English interface strings.

    English text is the msgid. Kodi shows a translation only if its msgid equals the English one
    (LocalizeStrings.cpp, LoadPO), so a downloaded language pack falls back to our English string
    where its own would say Kodi.
    """
    if '"' in cfg["credit"] or "\\" in cfg["credit"]:
        raise LanternError("credit must not contain quotes or backslashes")
    out, context, in_id = [], None, False
    for line in text.split("\n"):
        found = re.match(r'msgctxt "#(\d+)"', line)
        if found:
            context = found.group(1)
        if not line.startswith('"'):
            in_id = line.startswith("msgid ")
            if in_id and context == CREDIT_ID:
                out.append(f'msgid "{cfg["credit"]}"')
                continue
        elif in_id and context == CREDIT_ID:
            continue
        if in_id:
            line = re.sub(r"\bKodi\b", cfg["app"]["name"], line)
        out.append(line)
    return "\n".join(out)


def is_removed(cfg, name):
    """Whether distro.json drops this base asset."""
    return (any(name.startswith(f"addons/{addon}/") for addon in cfg["remove_addons"])
            or any(fnmatch.fnmatchcase(name, pattern) for pattern in cfg["remove_assets"]))


def pyc_source(name):
    """assets path of the .py a __pycache__ entry belongs to, or None."""
    match = re.fullmatch(r"((?:.*/)?)__pycache__/([^/]+)\.cpython-\d+\.pyc", name)
    return f"{match.group(1)}{match.group(2)}.py" if match else None


def unchecked_pyc(data, source_size):
    """Turn a timestamp .pyc into an unchecked hash one (PEP 552), or None if it is not its source's.

    Kodi unpacks its assets on the device with fresh timestamps, so every timestamp .pyc in the
    official APK is stale on arrival and Python compiles the module again. Only the header differs
    between the two kinds. The hash field is not read when the check bit is clear.
    """
    magic, flags, _, size = struct.unpack_from("<4sIII", data)
    if flags & 1:  # hash based already, as Python writes them under SOURCE_DATE_EPOCH: skip the check
        return magic + struct.pack("<I", 1) + data[8:]
    if flags or size != source_size:
        return None
    return magic + struct.pack("<I", 1) + bytes(8) + data[16:]


def build(cfg, read, base_names, profile=None, addons=None, log=print):
    """Return (files, removed): new or replaced asset files, and base assets to leave out.

    read(name) returns the bytes of a base asset, base_names lists them all.
    """
    addons = Path(addons or ROOT / "addons")
    files, added = {}, []
    name_file = DISTRO / "branding/NAME"
    if name_file.read_text("utf-8").strip() != cfg["app"]["name"]:
        raise LanternError("distro/branding was drawn for another name, run `lantern art`")
    for relative, path in walk(DISTRO / "branding/assets"):
        files[relative] = path.read_bytes()
    for relative, path in walk(DISTRO / "overlay"):
        data = path.read_bytes()
        if relative.endswith(TEMPLATE_SUFFIXES):
            data = substitute(data.decode("utf-8"), cfg).encode("utf-8")
            ET.fromstring(data)
        files[relative] = data
    for name, source in LICENCES.items():
        files[name] = (ROOT / source).read_bytes()
    for directory in sorted(p for p in addons.iterdir() if (p / "addon.xml").exists()):
        added.append(addon_id(directory))
        for relative, path in walk(directory):
            files[f"addons/{directory.name}/{relative}"] = path.read_bytes()
    if addons == ROOT / "addons":
        from . import playback
        added += vendor.install(files)
        playback.apply(files)
        vendor.bridge(files)
    if not added:
        log("warning: no add-ons to bundle")
    ours = scrapers.build(cfg, read, base_names)
    if ours and not cfg.get("tmdb_api_key"):
        log("warning: tmdb_api_key in distro.json is empty, so film lookups use the key of Team Kodi's scrapers")
    files.update(ours)
    added += scrapers.ids(ours)
    if MANIFEST in files:
        raise LanternError(f"{MANIFEST} is generated, remove it from distro/overlay")
    files[MANIFEST] = patch_manifest(read(MANIFEST).decode("utf-8"), added,
                                     cfg["remove_addons"]).encode("utf-8")
    if STRINGS in base_names:
        files[STRINGS] = rebrand_strings(read(STRINGS).decode("utf-8"), cfg).encode("utf-8")
    if profile:
        data = Path(profile).read_text("utf-8")
        check_profile(data, addons)
        if any(s.get("password") for s in json.loads(data).get("sources", [])):
            log("warning: the baked profile holds a password that anyone with the APK can read")
        if json.loads(data).get("live_tv"):
            log("warning: the baked profile holds a Live TV address, often with a login in it, that anyone with the APK can read")
        files[PROFILE] = data.encode("utf-8")
    removed = {name for name in base_names if name not in files and is_removed(cfg, name)}
    return files, removed


def apply_to_dir(cfg, target, profile=None, addons=None, log=print):
    """Lay the overlay over a staged asset directory (source back end)."""
    target = Path(target)
    if not (target / MANIFEST).exists():
        raise LanternError(f"{target} is not a Kodi asset root")
    names = {p.relative_to(target).as_posix() for p in target.rglob("*") if p.is_file()}
    files, removed = build(cfg, lambda name: (target / name).read_bytes(), names, profile, addons,
                           log)
    for name in removed:
        (target / name).unlink()
    for name in names - removed:
        source = pyc_source(name)
        if source:
            size = (target / source).stat().st_size if source in names - removed else -1
            data = unchecked_pyc((target / name).read_bytes(), size)
            if data is None:
                (target / name).unlink()
            else:
                (target / name).write_bytes(data)
    for name, data in files.items():
        path = target / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    log(f"overlay: {len(files)} files written, {len(removed)} removed")
    return files, removed

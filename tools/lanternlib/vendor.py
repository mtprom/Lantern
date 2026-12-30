"""Resolve pinned Python add-ons at build time. No TV-side installation or download."""

import hashlib
import io
import json
import stat
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from .config import DISTRO, LanternError, cache_dir
from .fetch import fetch

VENDOR = DISTRO / "addons"
MODULES = "addons/plugin.video.umbrella/resources/lib/modules/"


def _unpack(files, addon, archive):
    for entry in archive.infolist():
        name = entry.filename
        parts = name.rstrip("/").split("/")
        if (parts[0] != addon or any(p in ("", ".", "..") for p in parts)
                or "\\" in name or stat.S_ISLNK(entry.external_attr >> 16)):
            raise LanternError(f"unsafe entry in {addon}: {name}")
        if entry.is_dir():
            continue
        target = f"addons/{name}"
        if target in files:
            raise LanternError(f"duplicate add-on file: {target}")
        files[target] = archive.read(entry)


def archive_path(addon, pin, folder=VENDOR):
    """Use the offline source bundle when available, otherwise fill the build cache."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", addon) or not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9._-]*", pin["version"]):
        raise LanternError("invalid add-on pin")
    name = f"{addon}-{pin['version']}.zip"
    local = folder / name
    if local.is_file():
        return local
    return fetch([pin["url"]], pin["sha256"], cache_dir() / "addons" / name, size=32 << 20)


def install(files, folder=VENDOR):
    """Return IDs to enable in the system manifest, checking each source before use."""
    pins = json.loads((folder / "lock.json").read_text("utf-8"))
    for addon, pin in pins.items():
        path = archive_path(addon, pin, folder)
        try:
            data = path.read_bytes()
            if hashlib.sha256(data).hexdigest() != pin["sha256"]:
                raise LanternError(f"{path.name}: SHA-256 mismatch")
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                _unpack(files, addon, archive)
            root = ET.fromstring(files[f"addons/{addon}/addon.xml"])
        except (OSError, zipfile.BadZipFile, ET.ParseError, KeyError) as exc:
            raise LanternError(f"cannot bundle {path.name}: {exc}") from exc
        if root.get("id") != addon or root.get("version") != pin["version"]:
            raise LanternError(f"{path.name} does not match its addon.xml")
        for dependency in root.findall("requires/import"):
            name = dependency.get("addon")
            if name != "xbmc.python" and name not in pins and dependency.get("optional") != "true":
                raise LanternError(f"{addon}: missing required dependency {name}")
    return list(pins)


def _patch(files, path, edits):
    text = files[path].decode("utf-8").replace("\r\n", "\n")
    for old, new, count in edits:
        if text.count(old) != count:
            raise LanternError(f"review the Lantern integration in {path}: expected {count} copies of {old!r}")
        text = text.replace(old, new)
    text = "# Modified by Lantern, December 2026: embedded account and catalogue support.\n" + text
    compile(text, path, "exec")
    files[path] = text.encode("utf-8")


def bridge(files):
    """Dispatch account and catalogue requests inside Umbrella's own interpreter."""
    prefix = "addons/plugin.video.umbrella/"
    marker = "\taction = params.get('action')"
    hook = """
	if action == 'lantern_data':
		from resources.lib.modules import lantern_data
		return lantern_data.serve(params)
	if action in ('lantern_auth', 'lantern_revoke', 'lantern_tb_auth', 'lantern_tb_revoke'):
		from resources.lib.modules import lantern_accounts
		return lantern_accounts.run(action)"""
    _patch(files, MODULES + "router.py", [(marker, marker + hook, 1)])
    files[MODULES + "lantern_data.py"] = files["addons/plugin.video.lantern/lantern_data.py"]
    files[MODULES + "lantern_accounts.py"] = Path(__file__).with_name("lantern_accounts.py").read_bytes()
    # Keep upstream exit behavior for routes other than Lantern's external calls.
    check = "\tif 'umbrella' not in getInfoLabel('Container.PluginName'): sys.exit(1)"
    _patch(files, prefix + "umbrella.py", [(check,
        "\tfrom urllib.parse import parse_qs\n"
        "\tif not parse_qs(sys.argv[2].lstrip('?')).get('action', [''])[0].startswith(('lantern_', 'play_Item')):\n\t" + check, 1)])
    _patch(files, MODULES + "trakt.py", [
        ("def traktAuth(fromSettings=0):", "def traktAuth(fromSettings=0, lantern=False):", 1),
        ("deviceCode = getTraktDeviceToken(traktDeviceCode)",
         "deviceCode = getTraktDeviceToken(traktDeviceCode, lantern=lantern)", 1),
        ("def getTraktDeviceToken(traktDeviceCode):",
         "def getTraktDeviceToken(traktDeviceCode, lantern=False):", 1),
        ("if control.setting('dialogs.useumbrelladialog') == 'true':",
         "if lantern or control.setting('dialogs.useumbrelladialog') == 'true':", 1),
        ("if not control.yesnoDialog('Do you want to set Trakt",
         "if not lantern and not control.yesnoDialog('Do you want to set Trakt", 1),
        ("control.openSettings('5.1', 'plugin.video.umbrella')",
         "if not lantern: control.openSettings('5.1', 'plugin.video.umbrella')", 1),
        ("control.notification(message='Trakt Indicators Enabled",
         "if not lantern: control.notification(message='Trakt Indicators Enabled", 1),
        ("control.notification(message=40107, icon=trakt_icon)",
         "control.notification(title='Trakt', message=40107, icon=trakt_icon)", 1),
        ("control.notification(message=40108, icon=trakt_icon)",
         "control.notification(title='Trakt', message=40108, icon=trakt_icon)", 2),
    ])
    _patch(files, prefix + "resources/lib/debrid/torbox.py", [
        ("def auth(self):", "def auth(self, lantern=False):", 1),
        ("def remove_auth(self):", "def remove_auth(self, lantern=False):", 1),
        ("if getSetting('dialogs.useumbrelladialog') == 'true':",
         "if lantern or getSetting('dialogs.useumbrelladialog') == 'true':", 1),
        ("control.openSettings('6.6', 'plugin.video.umbrella')",
         "if not lantern: control.openSettings('6.6', 'plugin.video.umbrella')", 2),
        ("control.notification(message='TorBox", "control.notification(title='TorBox', message='TorBox", 6),
        ("control.notification(message='Error Authorizing TorBox'",
         "control.notification(title='TorBox', message='Error Authorizing TorBox'", 1),
    ])
    # Keep version migrations. Updates are delivered as a tested set with Lantern.
    _patch(files, prefix + "service.py", [
        ("repoVersion = control.addon('repository.umbrella').getAddonInfo('version')",
         "repoVersion = addonVersion", 1),
        ("repoName = 'repository.umbrella'", "repoName = 'Lantern bundle'", 1),
        ("\t\tif control.setting('general.checkAddonUpdates') == 'true':\n\t\t\tAddonCheckUpdate().run()", "", 1),
        ("window.setProperty('umbrella.updated', 'true')", "window.clearProperty('umbrella.updated')", 1),
        ("control.notification(message='Forced ", "# control.notification(message='Forced ", 3),
    ])
    _patch(files, "addons/script.module.cocoscrapers/lib/cocoscrapers/modules/control.py", [
        ("notification(title=addon_name, message=lang(32042).format(str(len(removed_settings))))",
         "if removed_settings: notification(title=addon_name, message=lang(32042).format(str(len(removed_settings))))", 1),
    ])
    _public_trailers(files)


def _public_trailers(files):
    """Use public trailer links. Remove the unused menu key and two credential patterns."""
    files[MODULES + "trailer.py"] = Path(__file__).with_name("lantern_trailer.py").read_bytes()
    menu = MODULES + "youtube_menu.py"
    key_line, = [line for line in files[menu].decode().splitlines() if line.strip().startswith("self.key_id = ")]
    _patch(files, menu, [(key_line, "", 1)])
    # Use the standard URL parser for legacy FTP library folders instead of a
    # credential-matching regular expression. Keep the original FTP semantics.
    library = MODULES + "library.py"
    text = files[library].decode().replace("\r\n", "\n")
    start = text.index("\t\t\t\tftparg = ")
    end = text.index("\t\t\t\tftp.quit()", start)
    _patch(files, library, [(text[start:end], """				from urllib.parse import urlsplit, unquote
				location = urlsplit(folder)
				ftp = FTP()
				ftp.connect(location.hostname, location.port or 21)
				ftp.login(unquote(location.username or ''), unquote(location.password or ''))
				path = unquote(location.path.lstrip('/'))
				try: ftp.cwd(path)
				except: ftp.mkd(path)
""", 1)])
    url = "addons/script.module.urllib3/lib/urllib3/util/url.py"
    text = files[url].decode().replace("\r\n", "\n")
    start = text.index('            print( urllib3.util.Url("https"')
    end = text.index('        """', start)
    _patch(files, url, [(text[start:end], "", 1)])

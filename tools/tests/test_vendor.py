import io
import json
import sys
import types
import xml.etree.ElementTree as ET
import zipfile

import pytest

from lanternlib import config, overlay, vendor


def test_real_addons_are_pinned_and_enabled():
    files, _ = overlay.build(config.load(), lambda name: b"<addons></addons>", set())
    manifest = ET.fromstring(files[overlay.MANIFEST])
    enabled = [item.text for item in manifest.findall("addon") if "optional" not in item.attrib]
    pins = json.loads((vendor.VENDOR / "lock.json").read_text())
    assert {"plugin.video.umbrella", "script.module.cocoscrapers", "script.module.requests"} <= pins.keys()
    for addon, pin in pins.items():
        assert enabled.count(addon) == 1
        doc = ET.fromstring(files[f"addons/{addon}/addon.xml"])
        assert doc.get("version") == pin["version"]
        for dep in doc.findall("requires/import"):
            if dep.get("optional") != "true" and dep.get("addon") != "xbmc.python":
                assert dep.get("addon") in enabled
    assert files[vendor.MODULES + "lantern_data.py"] == files["addons/plugin.video.lantern/lantern_data.py"]
    compile(files[vendor.MODULES + "router.py"], "router.py", "exec")


def test_catalogue_route_runs_inside_umbrella(monkeypatch):
    files = {"addons/plugin.video.lantern/lantern_data.py": b"pass"}
    vendor.install(files)
    vendor.bridge(files)
    calls = []
    modules = types.SimpleNamespace(control=None, lantern_data=types.SimpleNamespace(serve=calls.append))
    monkeypatch.setitem(sys.modules, "resources.lib.modules", modules)
    monkeypatch.setitem(sys.modules, "xbmc", types.SimpleNamespace(getInfoLabel=lambda _: "plugin.video.lantern"))
    monkeypatch.setattr(sys, "argv", ["plugin://plugin.video.umbrella/", "17", "?action=lantern_data&q=one+two"])
    router = types.ModuleType("router")
    exec(files[vendor.MODULES + "router.py"], router.__dict__)
    modules.router = router
    exec(files["addons/plugin.video.umbrella/umbrella.py"], {"__name__": "__main__"})
    assert calls == [{"action": "lantern_data", "q": "one two"}]


def test_bad_digest_refused_before_unpack(tmp_path):
    (tmp_path / "lock.json").write_text(json.dumps({"script.x": {"version": "1", "sha256": "0" * 64}}))
    (tmp_path / "script.x-1.zip").write_bytes(b"truncated")
    with pytest.raises(config.LanternError, match="SHA-256 mismatch"):
        vendor.install({}, tmp_path)


@pytest.mark.parametrize("path", ["other/addon.xml", "script.x/../other", "/script.x/escape", "script.x/a\\b"])
def test_archive_confined_to_addon(path):
    with zipfile.ZipFile(io.BytesIO(), "w") as archive:
        archive.writestr(path, "bad")
        with pytest.raises(config.LanternError, match="unsafe entry"):
            vendor._unpack({}, "script.x", archive)


@pytest.fixture(scope="module")
def embedded():
    files, _ = overlay.build(config.load(), lambda name: b"<addons></addons>", set())
    return files


@pytest.mark.parametrize("action,source,label", [
    ("lantern_auth", "1", "Trakt"),
    ("lantern_revoke", "0", "Local"),
    ("lantern_tb_auth", "true", None),
    ("lantern_tb_revoke", "false", None),
])
def test_account_routes_are_silent_and_clear_caches(monkeypatch, embedded, action, source, label):
    props, prefs, calls = {"umbrella_settings": "cached"}, {}, []
    window = types.SimpleNamespace(clearProperty=lambda k: props.pop(k, None), setProperty=props.__setitem__)
    control = types.SimpleNamespace(homeWindow=window, setSettingsDict=prefs.update,
                                    setSetting=prefs.__setitem__, _UNSET=object())

    def provider(name):
        def run(lantern=False):
            assert props["ln.authStarted"] == "1"
            assert "ln.authDone" not in props
            calls.append((name, lantern))
            return True
        return run

    trakt = types.SimpleNamespace(traktAuth=provider("lantern_auth"), traktRevoke=provider("lantern_revoke"))
    tb = types.SimpleNamespace(auth=provider("lantern_tb_auth"), remove_auth=provider("lantern_tb_revoke"))
    monkeypatch.setitem(sys.modules, "resources.lib.debrid.torbox", types.SimpleNamespace(TorBox=lambda: tb))
    accounts = types.ModuleType("lantern_accounts")
    modules = types.SimpleNamespace(control=control, trakt=trakt, lantern_accounts=accounts)
    monkeypatch.setitem(sys.modules, "resources.lib.modules", modules)
    exec(embedded[vendor.MODULES + "lantern_accounts.py"], accounts.__dict__)
    router = types.ModuleType("router")
    exec(embedded[vendor.MODULES + "router.py"], router.__dict__)
    router.router("?action=" + action)
    assert calls == [(action, action != "lantern_revoke")]
    assert props["ln.authDone"] == "1"
    assert "umbrella_settings" not in props
    if label:
        assert prefs["indicators.alt"] == prefs["scrobble.source"] == source
        assert prefs["indicators"] == prefs["scrobble"] == label
        assert prefs["trakt.markwatched"] == str(label == "Trakt").lower()
    else:
        assert prefs["torbox.enable"] == source


def test_cancelled_auth_preserves_preferences_and_marks_complete(monkeypatch, embedded):
    props = {"umbrella_settings": "cached"}
    window = types.SimpleNamespace(clearProperty=lambda k: props.pop(k, None), setProperty=props.__setitem__)
    control = types.SimpleNamespace(homeWindow=window, _UNSET=object())
    trakt = types.SimpleNamespace(traktAuth=lambda lantern: False)
    modules = types.SimpleNamespace(control=control, trakt=trakt)
    monkeypatch.setitem(sys.modules, "resources.lib.modules", modules)
    accounts = types.ModuleType("lantern_accounts")
    exec(embedded[vendor.MODULES + "lantern_accounts.py"], accounts.__dict__)
    accounts.run("lantern_auth")
    assert props["ln.authDone"] == "1"
    assert "umbrella_settings" not in props
    trakt.traktAuth = lambda lantern: (_ for _ in ()).throw(RuntimeError("offline"))
    with pytest.raises(RuntimeError, match="offline"):
        accounts.run("lantern_auth")
    assert props["ln.authDone"] == "1"


def test_shipped_files_pass_apk_secret_checks(embedded):
    from lanternlib import verify
    assert not [(path, kind) for path, data in embedded.items()
                for kind, pattern in verify.SECRETS if pattern.search(data)]


def test_trailer_preserves_youtube_links_without_api_keys(monkeypatch, embedded):
    launched = []
    control = types.SimpleNamespace(execute=launched.append)
    monkeypatch.setitem(sys.modules, "resources.lib.modules", types.SimpleNamespace(control=control))
    module = types.ModuleType("trailer")
    exec(embedded[vendor.MODULES + "trailer.py"], module.__dict__)
    module.Trailer().play(url="https://youtu.be/abcdefghijk?tracking=abc")
    assert 'https://www.youtube.com/watch?v=abcdefghijk"' in launched.pop()
    module.Trailer().play(name="A (title)", year=2003, url="https://example.com/arbitrary")
    assert 'https://www.youtube.com/results?search_query=A+%28title%29+2003+official+trailer"' in launched.pop()


def test_fetch_only_missing_archives_into_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("LANTERN_CACHE", str(tmp_path / "cache"))
    pin = {"version": "1", "url": "https://example.org/example.zip", "sha256": "0" * 64}
    calls = []
    def fetch(urls, digest, dest, size):
        calls.append((urls, digest, size))
        return dest
    monkeypatch.setattr(vendor, "fetch", fetch)
    assert vendor.archive_path("example", pin, tmp_path) == tmp_path / "cache/addons/example-1.zip"
    local = tmp_path / "example-1.zip"
    local.touch()
    assert vendor.archive_path("example", pin, tmp_path) == local
    assert calls == [([pin["url"]], pin["sha256"], 32 << 20)]
    with pytest.raises(config.LanternError):
        vendor.archive_path("../outside", pin, tmp_path)

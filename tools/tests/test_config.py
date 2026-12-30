import json

import pytest

from lanternlib import config


def edited(tmp_path, change):
    data = json.loads((config.DISTRO / "distro.json").read_text())
    change(data)
    path = tmp_path / "distro.json"
    path.write_text(json.dumps(data))
    return path


def test_shipped_config_is_valid():
    cfg = config.load()
    assert set(cfg["official_apks"]) >= {"arm64-v8a", "armeabi-v7a"}


@pytest.mark.parametrize("change", [
    lambda d: d["app"].update(id="Lantern"),
    lambda d: d["app"].update(id="app.lantern.tv;rm"),
    lambda d: d["app"].update(name="Two Words"),
    lambda d: d["app"].update(revision=100),
    lambda d: d["kodi"].update(commit="22.0rc2-Piers"),
    lambda d: d["official_apks"]["arm64-v8a"].update(sha256="abc"),
    lambda d: d.pop("kodi"),
])
def test_bad_config_is_refused(tmp_path, change):
    with pytest.raises(config.LanternError):
        config.load(edited(tmp_path, change))


def test_version_matches_the_official_apk():
    version = config.parse_version_txt(
        "VERSION_MAJOR 22\nVERSION_MINOR 0\nVERSION_TAG RC2\nVERSION_CODE 21.90.902\n")
    assert config.kodi_version(version) == ("22.0-RC2", 2190902)


def test_version_code_grows_with_revision_and_kodi():
    cfg = {"app": {"revision": 99}}
    assert config.version_code(cfg, 2190902) == 219090299
    assert config.version_code({"app": {"revision": 0}}, 2190903) > 219090299
    with pytest.raises(config.LanternError):
        config.version_code(cfg, 21000000)


def test_source_date_epoch_wins(monkeypatch):
    cfg = config.load()
    monkeypatch.delenv("SOURCE_DATE_EPOCH", raising=False)
    assert config.source_epoch(cfg) == cfg["kodi"]["commit_time"]
    monkeypatch.setenv("SOURCE_DATE_EPOCH", "5")
    assert config.source_epoch(cfg) == 5


def test_run_reports_the_failure():
    with pytest.raises(config.LanternError, match=r"sh failed \(3\):\nboom"):
        config.run(["sh", "-c", "echo boom >&2; exit 3"])

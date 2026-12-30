import json
import xml.etree.ElementTree as ET

import pytest

from lanternlib import config, overlay

BASE = """<addons>
  <addon>skin.estuary</addon>
  <addon optional="true">service.xbmc.versioncheck</addon>
</addons>
"""


PO = '''# Kodi Media Center language file
msgctxt "#9"
msgid "Kodi media center"
msgstr ""

msgctxt "#12397"
msgid "Kodi is brought to you "
"with love from the Kodi Foundation"
msgstr ""

msgctxt "#5"
msgid ""
"plugin.kodiak and Kodi"
msgstr "Kodi stays"
'''


@pytest.fixture
def cfg():
    return config.load()


@pytest.fixture
def addons(tmp_path):
    root = tmp_path / "addons/service.example"
    (root / "__pycache__").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "addon.xml").write_text('<addon id="service.example" version="1"/>')
    (root / "main.py").write_text("pass\n")
    (root / "__pycache__/main.pyc").write_bytes(b"x")
    (root / "tests/test_x.py").write_text("x")
    return root.parent


def read(name):
    return {overlay.MANIFEST: BASE, overlay.STRINGS: PO}[name].encode()


def quiet(*_):
    pass


def ids(text):
    return [a.text for a in ET.fromstring(text)]


def test_manifest_edit():
    text = overlay.patch_manifest(BASE, ["service.example"], ["service.xbmc.versioncheck"])
    assert ids(text) == ["skin.estuary", "service.example"]
    assert overlay.patch_manifest(text, ["service.example"], []) == text
    assert "optional" not in text


def test_build_ships_only_what_belongs(cfg, addons):
    names = {"media/splash.jpg", "media/other.png", "addons/service.xbmc.versioncheck/addon.xml",
             "python3.14/lib/python3.14/site-packages/Cryptodome/SelfTest/a/b.py",
             "python3.14/lib/python3.14/json/__init__.py"}
    files, removed = overlay.build(cfg, read, names, addons=addons, log=quiet)
    assert "addons/skin.estuary/xml/Startup.xml" in files  # from distro/overlay
    assert {n for n in files if n.startswith("addons/service.")} == {
        "addons/service.example/addon.xml", "addons/service.example/main.py"}
    assert names - removed == {"media/other.png", "python3.14/lib/python3.14/json/__init__.py"}
    assert ids(files[overlay.MANIFEST].decode()) == ["skin.estuary", "service.example"]
    assert files["media/splash.png"][:4] == b"\x89PNG"


def test_interface_strings_are_rebranded(cfg):
    text = overlay.rebrand_strings(PO, cfg)
    assert text == f'''# Kodi Media Center language file
msgctxt "#9"
msgid "Lantern media center"
msgstr ""

msgctxt "#12397"
msgid "{cfg["credit"]}"
msgstr ""

msgctxt "#5"
msgid ""
"plugin.kodiak and Lantern"
msgstr "Kodi stays"
'''
    assert overlay.rebrand_strings(text, cfg) == text


def test_templates_are_filled_in(cfg, addons):
    files, _ = overlay.build(cfg, read, set(), addons=addons, log=quiet)
    appliance = files["system/settings/appliance.xml"].decode()
    assert cfg["app"]["name"] in appliance and "@" not in appliance


def test_addon_id_must_match_directory(cfg, addons):
    (addons / "service.example/addon.xml").write_text('<addon id="other"/>')
    with pytest.raises(config.LanternError, match="must match"):
        overlay.build(cfg, read, set(), addons=addons, log=quiet)


def test_symlinks_are_refused(cfg, addons):
    (addons / "service.example/link").symlink_to("/etc/passwd")
    with pytest.raises(config.LanternError, match="symlink"):
        overlay.build(cfg, read, set(), addons=addons, log=quiet)


def test_renamed_app_needs_new_art(cfg, addons):
    cfg["app"]["name"] = "Other"
    with pytest.raises(config.LanternError, match="lantern art"):
        overlay.build(cfg, read, set(), addons=addons, log=quiet)


def test_baked_profile_uses_the_addons_own_rules(cfg, tmp_path):
    source = {"name": "Films", "url": "smb://nas/films/", "content": "movies"}
    path = tmp_path / "profile.json"
    path.write_text(json.dumps({"version": 1, "name": "x", "sources": [source]}))
    files, _ = overlay.build(cfg, read, set(), profile=path, log=quiet)
    assert json.loads(files[overlay.PROFILE])["name"] == "x"
    source["url"] = "smb://user:secret@nas/films/"
    path.write_text(json.dumps({"version": 1, "name": "x", "sources": [source]}))
    with pytest.raises(config.LanternError) as error:
        overlay.build(cfg, read, set(), profile=path, log=quiet)
    assert "secret" not in str(error.value)


def test_a_baked_live_tv_address_brings_a_warning(cfg, tmp_path):
    path, said = tmp_path / "profile.json", []
    path.write_text(json.dumps({"version": 1, "sources": [], "live_tv": "http://tv.example/list.m3u"}))
    overlay.build(cfg, read, set(), profile=path, log=said.append)
    assert any("Live TV address" in line and "tv.example" not in line for line in said)


def pyc(flags=0, size=3):
    import struct
    return struct.pack("<4sIII", b"\x2b\x0e\r\n", flags, 1700000000, size) + b"code"


def test_stale_pyc_becomes_unchecked():
    data = overlay.unchecked_pyc(pyc(), 3)
    assert data == b"\x2b\x0e\r\n" + b"\1\0\0\0" + bytes(8) + b"code"
    assert overlay.unchecked_pyc(data, 99) == data
    assert overlay.unchecked_pyc(pyc(), 4) is None


def test_python_accepts_the_rewritten_header(tmp_path):
    import os
    import py_compile
    import subprocess
    import sys
    source = tmp_path / "m.py"
    source.write_text("print('cached')\n")
    cached = py_compile.compile(str(source), invalidation_mode=py_compile.PycInvalidationMode.TIMESTAMP)
    size = source.stat().st_size
    data = overlay.unchecked_pyc(open(cached, "rb").read(), size)
    open(cached, "wb").write(data)
    # Same length, other text, other time: only an unchecked .pyc still says "cached".
    source.write_text("print('source')\n")
    os.utime(source, (1, 1))
    out = subprocess.run([sys.executable, "-B", "-c", "import m"], cwd=tmp_path,
                         env={**os.environ, "PYTHONPATH": str(tmp_path)},
                         capture_output=True, text=True, check=True).stdout
    assert out == "cached\n"


def test_apply_to_dir_twice_gives_the_same_tree(cfg, addons, tmp_path):
    stage = tmp_path / "work/assets"
    (stage / "system").mkdir(parents=True)
    (stage / "media").mkdir()
    (stage / overlay.MANIFEST).write_text(BASE)
    (stage / "media/splash.jpg").write_bytes(b"kodi")
    (stage / "__pycache__").mkdir()
    (stage / "m.py").write_bytes(b"abc")
    (stage / "__pycache__/m.cpython-314.pyc").write_bytes(pyc())
    (stage / "__pycache__/gone.cpython-314.pyc").write_bytes(pyc())

    def snapshot():
        return {p.relative_to(stage).as_posix(): p.read_bytes()
                for p in stage.rglob("*") if p.is_file()}

    overlay.apply_to_dir(cfg, stage, addons=addons, log=quiet)
    first = snapshot()
    overlay.apply_to_dir(cfg, stage, addons=addons, log=quiet)
    assert snapshot() == first
    assert "media/splash.jpg" not in first
    assert "__pycache__/gone.cpython-314.pyc" not in first
    assert first["__pycache__/m.cpython-314.pyc"][4] == 1


def test_wrong_directory_is_refused(cfg, tmp_path):
    with pytest.raises(config.LanternError, match="not a Kodi asset root"):
        overlay.apply_to_dir(cfg, tmp_path)

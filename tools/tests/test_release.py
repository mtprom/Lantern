import subprocess
import zipfile

import pytest

import privacy_scan
from lanternlib import apkzip, config, export, package, signing


def entries(**extra):
    base = {"assets/a.py": b"x = 1\n", "assets/same.txt": b"same"}
    return {n: apkzip.Entry.from_bytes(n, d) for n, d in {**base, **extra}.items()}


def addon(platform):
    return b"<addon><platform>" + platform + b"</platform></addon>"


def test_merge_shares_assets_and_joins_platforms():
    name = "assets/addons/peripheral.x/addon.xml"
    pyc = "assets/__pycache__/a.cpython-314.pyc"
    out = package.merge(entries(**{name: addon(b"android-aarch64"), pyc: b"one", "lib/arm64-v8a/a.so": b"64"}),
                        entries(**{name: addon(b"android-armv7"), pyc: b"two", "lib/armeabi-v7a/a.so": b"32"}))
    assert out[name].content() == addon(b"android-aarch64 android-armv7")
    assert out[pyc].content() == b"one"
    assert {"lib/arm64-v8a/a.so", "lib/armeabi-v7a/a.so", "assets/same.txt"} <= set(out)


@pytest.mark.parametrize("changed", [
    {"assets/same.txt": b"other"},
    {"assets/addons/x/addon.xml": b"<addon version='2'><platform>a</platform></addon>"},
    {"assets/a.py": b"x = 2\n", "assets/__pycache__/a.cpython-314.pyc": b"two"}])
def test_merge_refuses_other_differences(changed):
    first = entries(**{"assets/addons/x/addon.xml": addon(b"a"), "assets/__pycache__/a.cpython-314.pyc": b"one"})
    with pytest.raises(config.LanternError, match="differs between the ABIs"):
        package.merge(first, entries(**changed))


def test_hidden_path_keeps_the_length():
    data = b"\0/data/me/build/a.c\0/data/me/builder\0"
    out = package.hide_path(data, "/data/me/build")
    assert len(out) == len(data) and b"/data/me/build/" not in out and b"/data/me/builder" in out
    with pytest.raises(config.LanternError):
        package.hide_path(data, "/work")


def test_release_key_comes_from_outside_the_repository(monkeypatch, tmp_path):
    store, secret = tmp_path / "k.p12", tmp_path / "pass"
    store.write_bytes(b"x")
    secret.write_text("word\n")
    monkeypatch.setenv("LANTERN_KEYSTORE", str(store))
    monkeypatch.delenv("LANTERN_KEYSTORE_PASSWORD", raising=False)
    monkeypatch.delenv("LANTERN_KEY_ALIAS", raising=False)
    with pytest.raises(config.LanternError, match="PASSWORD"):
        signing.key()
    monkeypatch.setenv("LANTERN_KEYSTORE_PASSWORD_FILE", str(secret))
    assert signing.key() == (store, "release", "word")
    monkeypatch.setattr(signing, "ROOT", tmp_path)
    with pytest.raises(config.LanternError, match="inside the repository"):
        signing.key()


def test_signer_kinds():
    assert signing.kind("ab", "CN=Lantern", "ab") == "release"
    assert signing.kind("ab", "CN=Lantern", "cd") == signing.kind("ab", "CN=Lantern", "") == "unknown"
    assert signing.kind("ab", signing.DEBUG_DN, "ab") == "debug"


def scan(tmp_path, name, data, *words):
    path = tmp_path / "tree" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return [item[1] for item in privacy_scan.scan([tmp_path / "tree"], words) if not item[4]]


@pytest.mark.parametrize("data,kind", [
    (b"write to jane@mail.test", "e-mail address"),
    (b"https://claude.ai/code/session_0123456789abcdefghijkl", "session link"),
    (b"\0/home/jane/build/x.c\0", "private path"),
    (b"\xff\xfe" + "/home/jane/x".encode("utf-16-le"), "private path"),
    (b"http://jane:pw@nas.test/", "login in a URL"),
    (b"-----BEGIN PRIVATE KEY-----\nMIIE", "private key"),
    (b"ghp_" + b"a1" * 18, "token"),
    (b"api_key = '" + b"0f" * 16 + b"'", "API key"),
])
def test_scan_finds(tmp_path, data, kind):
    assert kind in scan(tmp_path, "docs/a.txt", data)


def test_scan_names_words_and_allowed(tmp_path):
    import re
    assert scan(tmp_path, "x/key.p12", b"") == ["unexpected file"]
    (tmp_path / "tree/x/key.p12").unlink()
    assert scan(tmp_path, "a.md", b"noreply@anthropic.com x@example.com special://home/userdata/a") == []
    assert scan(tmp_path, "a.md", b"Jane said so", re.compile(b"Jane")) == ["private word"]


def test_scan_reads_apks_and_is_strict_with_our_files(tmp_path):
    apk = tmp_path / "x.apk"
    with zipfile.ZipFile(apk, "w") as archive:
        archive.writestr("assets/addons/script.x/a.py", "jane@mail.test")
        archive.writestr("assets/addons/service.lantern.setup/a.py", "jane@mail.test")
        archive.writestr("lib/arm64-v8a/a.so", b"\0/home/user/build/a.c\0")
    found = [(i[1], i[2]) for i in privacy_scan.scan([apk]) if not i[4]]
    assert found == [("e-mail address", "assets/addons/service.lantern.setup/a.py"),
                     ("private path", "lib/arm64-v8a/a.so")]
    assert privacy_scan.main([str(apk)]) == 1


def test_export_leaves_internal_files_out(tmp_path):
    def git(*args):
        subprocess.run(["git", "-c", "user.name=a", "-c", "user.email=a@example.com", "-c", "commit.gpgsign=false",
                        *args], cwd=tmp_path, check=True, capture_output=True)
    for name, text in {"docs/HANDOFF.md": "x", "docs/A.md": "see HANDOFF.md, /home/user/build/x", "tests/t.py": "y",
                       "distro/patches/0001-a.patch": "Text\nClaude-Session: https://x\n---\n", "a/__pycache__/b.pyc": "z"}.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    git("init", "-q")
    with pytest.raises(config.LanternError, match="uncommitted"):
        export.files(tmp_path)
    git("add", "-f", ".")
    git("commit", "-qm", "x")
    out = {name: data for name, data, _ in export.files(tmp_path)}
    assert out == {"docs/A.md": b"see HANDOFF.md, /path/to/build/x", "tests/t.py": b"y",
                   "distro/patches/0001-a.patch": b"Text\n---\n"}
    assert export.dangling(export.files(tmp_path)) == ["docs/A.md: HANDOFF.md"]

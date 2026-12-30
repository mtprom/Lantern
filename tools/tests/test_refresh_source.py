import hashlib
import io
import json
import tarfile

import pytest

import refresh_source as rs


def fake_archive(tmp_path, monkeypatch):
    path = tmp_path / "base.tar.gz"
    config = json.dumps({"app": {"revision": 1}, "kodi": {"commit_time": 1}, "require_addons": []}).encode()
    originals = {rs.CONFIG: (config, 0o644), "distro/patches/1.patch": (b"diff", 0o644)}
    items = {"kodi/hello": b"hello", "lantern/old": b"gone"}
    items.update({"lantern/" + name: data for name, (data, _) in originals.items()})
    items["SHA256SUMS"] = rs.sums({k: hashlib.sha256(v).hexdigest() for k, v in items.items()})
    with tarfile.open(path, "w:gz") as tar:
        for name, data in items.items():
            info = tarfile.TarInfo(rs.ROOT + name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        link = tarfile.TarInfo(rs.ROOT + "kodi/link")
        link.type, link.linkname = tarfile.SYMTYPE, "hello"
        tar.addfile(link)
    monkeypatch.setattr(rs, "BASE", hashlib.sha256(path.read_bytes()).hexdigest())
    originals["old"] = (b"gone", 0o644)
    monkeypatch.setattr(rs, "current", lambda: originals)
    return path, originals


def test_unchanged_native_inputs_and_refreshed_sources(tmp_path, monkeypatch):
    src, repo = fake_archive(tmp_path, monkeypatch)
    repo["addons/new.py"] = b"pass", 0o755
    out = tmp_path / "updated.tar.gz"
    rs.refresh(src, out)
    hashes, links, modes, copied = rs.inspect_archive(out)
    assert copied == repo
    assert modes["lantern/addons/new.py"] == 0o755
    assert hashes["kodi/hello"] == hashlib.sha256(b"hello").hexdigest()
    assert links == {"kodi/link": "hello"}
    with pytest.raises(FileExistsError):
        rs.refresh(src, out)


def test_native_changes_require_fresh_build(tmp_path, monkeypatch):
    src, repo = fake_archive(tmp_path, monkeypatch)
    repo["distro/patches/1.patch"] = b"modified", 0o644
    out = tmp_path / "updated.tar.gz"
    with pytest.raises(rs.LanternError, match="native"):
        rs.refresh(src, out)
    assert not out.exists()
    src.write_bytes(b"wrong file")
    with pytest.raises(rs.LanternError, match="original"):
        rs.refresh(src, out)


def test_current_adds_verified_original_sources(monkeypatch, tmp_path):
    package = tmp_path / "provider.zip"
    package.write_bytes(b"pinned data")
    lock = {"provider": {"version": "1", "sha256": hashlib.sha256(package.read_bytes()).hexdigest()}}
    monkeypatch.setattr(rs.export, "files", lambda: [(rs.LOCK, json.dumps(lock).encode(), 0o644)])
    monkeypatch.setattr(rs.vendor, "archive_path", lambda addon, pin: package)
    assert rs.current()["distro/addons/provider-1.zip"] == (b"pinned data", 0o644)
    package.write_bytes(b"altered")
    with pytest.raises(rs.LanternError, match="SHA-256"):
        rs.current()

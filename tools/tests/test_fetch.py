import hashlib

import pytest

from lanternlib import fetch
from lanternlib.config import LanternError

GOOD = b"official"
PIN = hashlib.sha256(GOOD).hexdigest()


@pytest.fixture
def network(monkeypatch):
    served, seen = {}, []

    def download(url, dest, max_size):
        seen.append(url)
        if url not in served:
            raise OSError("unreachable")
        with open(dest, "wb") as out:
            out.write(served[url])

    monkeypatch.setattr(fetch, "_download", download)
    return served, seen


def test_falls_back_when_a_mirror_is_down_or_tampered(network, tmp_path):
    served, seen = network
    served.update({"https://b/x": b"tampered", "https://c/x": GOOD})
    dest = fetch.fetch(["https://a/x", "https://b/x", "https://c/x"], PIN, tmp_path / "x")
    assert dest.read_bytes() == GOOD
    assert seen == ["https://a/x", "https://b/x", "https://c/x"]


def test_wrong_hash_leaves_nothing_behind(network, tmp_path):
    network[0]["https://b/x"] = b"tampered"
    with pytest.raises(LanternError, match="expected"):
        fetch.fetch(["https://b/x"], PIN, tmp_path / "x")
    assert list(tmp_path.iterdir()) == []


def test_cache_is_checked_every_time(network, tmp_path):
    served, seen = network
    served["https://a/x"] = GOOD
    (tmp_path / "x").write_bytes(b"rotten")
    fetch.fetch(["https://a/x"], PIN, tmp_path / "x", log=lambda *_: None)
    fetch.fetch(["https://a/x"], PIN, tmp_path / "x")
    assert len(seen) == 1


def test_plain_http_is_refused(network, tmp_path):
    with pytest.raises(LanternError, match="https"):
        fetch.fetch(["http://a/x"], PIN, tmp_path / "x")


def test_unknown_abi():
    with pytest.raises(LanternError, match="known: x"):
        fetch.official_apk({"official_apks": {"x": {}}}, "mips")

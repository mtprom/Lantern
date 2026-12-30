import struct

import pytest

from lanternlib import config
from refresh_apk import OLD_CODE, assemble, revision


def test_only_increment_pinned_revision():
    old = struct.pack("<I", OLD_CODE)
    cfg = config.load()
    assert revision(b"manifest" + old, cfg) == b"manifest" + struct.pack("<I", 219090202)
    for unexpected in (old + old, b"unrelated"):
        with pytest.raises(config.LanternError):
            revision(unexpected, cfg)
    cfg["app"]["revision"] = 1
    with pytest.raises(config.LanternError):
        revision(old, cfg)


def test_refuse_unrecognized_base_apk(tmp_path):
    base = tmp_path / "base.apk"
    base.write_bytes(b"invalid")
    with pytest.raises(config.LanternError, match="original Lantern"):
        assemble(base, tmp_path / "candidate.apk", config.load())

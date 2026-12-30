import struct

import pytest

from lanternlib import art, pngpix, verify

TREE = '''N: android=http://schemas.android.com/apk/res/android (line=2)
  E: manifest (line=2)
    A: package="app.lantern.tv" (Raw: "app.lantern.tv")
      E: application (line=9)
        A: http://schemas.android.com/apk/res/android:extractNativeLibs(0x010104ea)=true
          E: activity (line=10)
            A: http://schemas.android.com/apk/res/android:name(0x01010003)="a.Main" (Raw: "a.Main")
              E: intent-filter (line=11)
                  E: action (line=12)
                    A: http://schemas.android.com/apk/res/android:name(0x01010003)="android.intent.action.MAIN" (Raw: "android.intent.action.MAIN")
                  E: category (line=13)
                    A: http://schemas.android.com/apk/res/android:name(0x01010003)="android.intent.category.LAUNCHER" (Raw: "android.intent.category.LAUNCHER")
          E: activity (line=20)
            A: http://schemas.android.com/apk/res/android:name(0x01010003)="a.Other" (Raw: "a.Other")
'''


def test_xmltree_parser():
    manifest = verify.parse_xmltree(TREE)
    assert manifest[1]["package"] == "app.lantern.tv"
    application = verify.children(manifest, "application")[0]
    assert application[1]["extractNativeLibs"] == "true"
    assert len(verify.children(application, "activity")) == 2
    found = verify.launcher_activities(application)
    assert found == {verify.LAUNCHERS[0]: ["a.Main"], verify.LAUNCHERS[1]: []}


@pytest.mark.parametrize("text,kind", [
    (b"-----BEGIN RSA PRIVATE KEY-----", "private key"),
    (b"<path>smb://user:hunter2@nas/films</path>", "login in a URL"),
    (b"ghp_" + b"a1" * 18, "GitHub token"),
])
def test_secrets_are_found(text, kind):
    assert [k for k, p in verify.SECRETS if p.search(text)] == [kind]


@pytest.mark.parametrize("text", [b"http://localhost:8080/x@y", b"https://a.b/c:d@e",
                                  b"-----BEGIN CERTIFICATE-----", b"http://%s:%s@host"])
def test_ordinary_text_is_not_a_secret(text):
    assert not [k for k, p in verify.SECRETS if p.search(text)]


def elf(align):
    head = b"\x7fELF" + bytes([2, 1, 1]) + bytes(9)
    head += struct.pack("<HHIQQQIHHHHHH", 3, 183, 1, 0, 64, 0, 0, 64, 56, 2, 0, 0, 0)
    size = 0x1000
    loads = struct.pack("<IIQQQQQQ", 1, 5, 0, 0, 0, size, size, align)
    dynamic = struct.pack("<IIQQQQQQ", 2, 4, 0x200, 0x200, 0, 48, 48, 8)
    body = bytearray(size)
    body[:len(head + loads + dynamic)] = head + loads + dynamic
    body[0x200:0x230] = struct.pack("<qQqQqQ", 5, 0x300, 1, 1, 0, 0)
    body[0x300:0x30c] = b"\0libkodi.so\0"
    return bytes(body)


def test_elf_reader():
    assert verify.elf_info(elf(0x4000)) == (True, 0x4000, ["libkodi.so"])
    assert verify.elf_info(elf(0x1000))[1] == 0x1000


def test_report_fails_on_failure_only(capsys):
    assert verify.report([("ok", "a", ""), ("warn", "b", "x")])
    assert not verify.report([("ok", "a", ""), ("FAIL", "b", "x")])
    assert "1 failed" in capsys.readouterr().out


def test_png_reader_sees_through_recompression():
    image = pytest.importorskip("PIL.Image")
    import io
    icon = art.icon(48)
    for mode in ("RGB", "RGBA"):
        out = io.BytesIO()
        image.open(io.BytesIO(icon)).convert(mode).save(out, "PNG", optimize=True)
        assert out.getvalue() != icon and pngpix.same(icon, out.getvalue())
    assert not pngpix.same(icon, art.initial("Lantern", 48))
    width, height, data = pngpix.pixels(icon)
    assert data == image.open(io.BytesIO(icon)).tobytes() and (width, height) == (48, 48)


def test_another_name_is_set_in_block_letters():
    outlines, blocks = art.word("Lantern"), art.word("Other Name")
    assert len(outlines[0][1]) != len(blocks[0][1]) and blocks[0][0] == art.CREAM
    left, top, right, bottom = art.bounds(art.lockup("A much longer name", 320, 180, 60))
    assert left > 0 and right < 320 and top > 0 and bottom < 180
    with pytest.raises(ValueError, match="no glyph"):
        art.word("Ünicode")


def test_where_the_picture_is_used():
    """The launcher, the startup screen and the setup screen, and nowhere else."""
    from lanternlib import config, overlay
    used = [r for folder in (config.DISTRO / "overlay", config.ROOT / "addons") for r, path in overlay.walk(folder)
            if b"lantern-mark" in path.read_bytes()]
    assert sorted(used) == ["addons/skin.estuary/xml/Startup.xml",
                            "service.lantern.setup/resources/skins/default/1080i/lantern-setup.xml"]
    produced = art.files("Lantern")
    plain = {"assets/media/banner.png": art.banner(320, 180, "Lantern"), "assets/media/icon256x256.png": art.icon(256), "addon-icon.png": art.icon(256)}
    for name, picture in plain.items():
        assert not pngpix.same(produced[name](), picture), name


def test_path_commands():
    square, = art.flatten("M1 1H5V5L1 5Z")
    assert square == [(1, 1), (5, 1), (5, 5), (1, 5)]
    rows = art.render(6, 6, [((255, 0, 0), [square])], None)
    assert rows[0] == bytes(24) and rows[2] == bytes(4) + b"\xff\0\0\xff" * 4 + bytes(4)
    half, = art.flatten("M0 5A5 5 0 0 1 10 5Z")
    assert min(y for _, y in half) == pytest.approx(0, abs=0.01)
    with pytest.raises(ValueError, match="not supported"):
        art.flatten("M0 0C1 1 2 2 3 3")


def test_committed_art_is_current():
    from lanternlib import config
    cfg = config.load()
    directory = config.DISTRO / "branding"
    for relative, produce in art.files(cfg["app"]["name"]).items():
        data = (directory / relative).read_bytes()
        assert data == produce() or pngpix.same(data, produce()), relative
    for addon in ("service.lantern.setup", "plugin.video.lantern.tv"):
        assert (config.ROOT / f"addons/{addon}/resources/icon.png").read_bytes() == (directory / "addon-icon.png").read_bytes()

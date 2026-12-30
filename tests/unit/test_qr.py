import io

import pytest
from lantern.pairing import qr


def test_reed_solomon_known_answer():
    # Worked example for version 1-M ("HELLO WORLD") found in many QR tutorials.
    data = [32, 91, 11, 120, 209, 114, 220, 77, 67, 64, 236, 17, 236, 17, 236, 17]
    assert qr._ecc(data, 10) == [196, 35, 39, 119, 235, 215, 231, 226, 93, 23]


def test_format_and_version_bits():
    assert qr._bch(0b00101, 0x537, 10) ^ 0x5412 == 0b100000011001110
    assert qr._bch(7, 0x1F25, 12) == 0b000111110010010100


@pytest.mark.parametrize("length", [1, 14, 15, 26, 27, 42, 43, 52, 62, 63, 84, 85, 106, 107, 122, 123, 152, 153, 180, 181, 213])
def test_decodes_with_an_independent_decoder(length):
    zxing = pytest.importorskip("zxingcpp", exc_type=ImportError)
    image = pytest.importorskip("PIL.Image", exc_type=ImportError)
    text = ("http://192.168.1.20:53211/#" + "aZ09-_xQ" * 40)[:length]
    picture = image.open(io.BytesIO(qr.png(qr.encode(text), scale=4))).convert("L")
    results = zxing.read_barcodes(picture)
    assert [r.text for r in results] == [text]
    assert results[0].ec_level == "M"


def test_too_long():
    with pytest.raises(ValueError):
        qr.encode("x" * 214)

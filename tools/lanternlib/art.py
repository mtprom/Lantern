"""Draws the app's icons, banner and splash from the logo in distro/branding/logo.

mark.svg is the picture. It is for the launcher (icon and banner) and for the startup and setup screens,
and nowhere else: other places show the name alone, or its first letter in a square. wordmark.svg is the app's name as outlines, used only while its title is the
name in distro.json; any other name is set in the plain block letters below. To change the logo,
replace the two files and run `lantern art`; what it writes is committed under distro/branding.
Only what those files need of SVG is read: filled paths with M, L, H, V, Q, A and Z.
"""

import math
import re
import struct
import zlib
from pathlib import Path
from xml.etree import ElementTree

LOGO = Path(__file__).resolve().parents[2] / "distro/branding/logo"
NIGHT, TILE = (29, 25, 34), (58, 51, 66)
WHITE, CREAM, ACCENT = (255, 255, 255), (241, 239, 243), (192, 175, 207)

# Stroke letters on a 6 x 10 grid, only what the name needs.
LETTERS = {
    "A": [(0, 10, 3, 0), (3, 0, 6, 10), (1.3, 6.6, 4.7, 6.6)],
    "B": [(0, 0, 0, 10), (0, 0, 5, 0), (5, 0, 5, 5), (0, 5, 6, 5), (6, 5, 6, 10), (0, 10, 6, 10)],
    "C": [(6, 0, 0, 0), (0, 0, 0, 10), (0, 10, 6, 10)],
    "D": [(0, 0, 0, 10), (0, 0, 4, 0), (4, 0, 6, 2), (6, 2, 6, 8), (6, 8, 4, 10), (4, 10, 0, 10)],
    "E": [(0, 0, 0, 10), (0, 0, 6, 0), (0, 5, 5, 5), (0, 10, 6, 10)],
    "F": [(0, 0, 0, 10), (0, 0, 6, 0), (0, 5, 5, 5)],
    "G": [(6, 0, 0, 0), (0, 0, 0, 10), (0, 10, 6, 10), (6, 10, 6, 5), (6, 5, 3, 5)],
    "H": [(0, 0, 0, 10), (6, 0, 6, 10), (0, 5, 6, 5)],
    "I": [(3, 0, 3, 10)],
    "J": [(6, 0, 6, 10), (6, 10, 0, 10), (0, 10, 0, 7)],
    "K": [(0, 0, 0, 10), (6, 0, 0, 5), (0, 5, 6, 10)],
    "L": [(0, 0, 0, 10), (0, 10, 6, 10)],
    "M": [(0, 10, 0, 0), (0, 0, 3, 5), (3, 5, 6, 0), (6, 0, 6, 10)],
    "N": [(0, 10, 0, 0), (0, 0, 6, 10), (6, 10, 6, 0)],
    "O": [(0, 0, 6, 0), (6, 0, 6, 10), (6, 10, 0, 10), (0, 10, 0, 0)],
    "P": [(0, 10, 0, 0), (0, 0, 6, 0), (6, 0, 6, 5), (6, 5, 0, 5)],
    "Q": [(0, 0, 6, 0), (6, 0, 6, 10), (6, 10, 0, 10), (0, 10, 0, 0), (4, 8, 7, 11)],
    "R": [(0, 10, 0, 0), (0, 0, 6, 0), (6, 0, 6, 5), (6, 5, 0, 5), (2.5, 5, 6, 10)],
    "S": [(6, 0, 0, 0), (0, 0, 0, 5), (0, 5, 6, 5), (6, 5, 6, 10), (6, 10, 0, 10)],
    "T": [(0, 0, 6, 0), (3, 0, 3, 10)],
    "U": [(0, 0, 0, 10), (0, 10, 6, 10), (6, 10, 6, 0)],
    "V": [(0, 0, 3, 10), (3, 10, 6, 0)],
    "W": [(0, 0, 1.5, 10), (1.5, 10, 3, 5), (3, 5, 4.5, 10), (4.5, 10, 6, 0)],
    "X": [(0, 0, 6, 10), (6, 0, 0, 10)],
    "Y": [(0, 0, 3, 5), (6, 0, 3, 5), (3, 5, 3, 10)],
    "Z": [(0, 0, 6, 0), (6, 0, 0, 10), (0, 10, 6, 10)],
}


ARGUMENTS = {"M": 2, "L": 2, "H": 1, "V": 1, "Q": 4, "A": 7, "Z": 0}


def read_svg(path):
    """(title, [(colour, path data)])"""
    root = ElementTree.parse(path).getroot()
    space = "{http://www.w3.org/2000/svg}"
    return root.findtext(space + "title"), [
        (tuple(bytes.fromhex(p.get("fill")[1:])), p.get("d")) for p in root.iter(space + "path")]


def _arc(x1, y1, r, large, sweep, x2, y2):
    """A circular arc, as points (SVG 1.1, F.6.5)."""
    dx, dy = (x1 - x2) / 2, (y1 - y2) / 2
    half = dx * dx + dy * dy
    r = max(r, math.sqrt(half))
    k = math.sqrt(max(0, (r * r - half) / half)) * (1 if large != sweep else -1)
    cx, cy = k * dy + (x1 + x2) / 2, -k * dx + (y1 + y2) / 2
    start, end = math.atan2(y1 - cy, x1 - cx), math.atan2(y2 - cy, x2 - cx)
    if sweep and end < start:
        end += 2 * math.pi
    if not sweep and end > start:
        end -= 2 * math.pi
    return [(cx + r * math.cos(start + (end - start) * i / 90),
             cy + r * math.sin(start + (end - start) * i / 90)) for i in range(1, 91)]


def flatten(data):
    """Path data as closed polygons."""
    polygons, x, y = [], 0, 0
    for command, text in re.findall(r"([A-Za-z])([^A-Za-z]*)", data):
        if command not in ARGUMENTS:
            raise ValueError(f"path command {command} is not supported")
        numbers, count = [float(n) for n in re.findall(r"-?(?:\d+\.?\d*|\.\d+)", text)], ARGUMENTS[command]
        for at in range(0, len(numbers), count or 1):
            n = numbers[at:at + count]
            if command == "M" and at == 0:
                polygons.append([])
            if command == "Q":
                points = [((1 - t) ** 2 * x + 2 * t * (1 - t) * n[0] + t * t * n[2],
                           (1 - t) ** 2 * y + 2 * t * (1 - t) * n[1] + t * t * n[3])
                          for t in (i / 8 for i in range(1, 9))]
            elif command == "A":
                points = _arc(x, y, n[0], n[3], n[4], n[5], n[6])
            else:
                points = [(n[0] if command != "V" else x, n[-1] if command != "H" else y)]
            polygons[-1] += points
            x, y = points[-1]
    return polygons


def _stroke(x1, y1, x2, y2, radius):
    """A line with round ends, as a polygon."""
    angle = math.atan2(y2 - y1, x2 - x1)
    return [(cx + radius * math.cos(angle + side + math.pi * i / 16),
             cy + radius * math.sin(angle + side + math.pi * i / 16))
            for cx, cy, side in ((x2, y2, -math.pi / 2), (x1, y1, math.pi / 2)) for i in range(17)]


def mark():
    """The picture: [(colour, polygons)]"""
    return [(ink, flatten(data)) for ink, data in read_svg(LOGO / "mark.svg")[1]]


def word(name):
    title, paths = read_svg(LOGO / "wordmark.svg")
    if title == name:
        return [(ink, flatten(data)) for ink, data in paths]
    missing = sorted(set(name.upper()) - set(LETTERS) - {" "})
    if missing:
        raise ValueError(f"no glyph for {missing[0]!r}")
    return [(CREAM, [_stroke(a + i * 9, b, c + i * 9, d, 0.75) for i, letter in enumerate(name.upper())
                     for a, b, c, d in LETTERS.get(letter, ())])]


def bounds(shapes):
    xs, ys = zip(*(point for _, polygons in shapes for polygon in polygons for point in polygon))
    return min(xs), min(ys), max(xs), max(ys)


def fit(shapes, x, y, height):
    """The shapes scaled to that height, with the top left corner at x, y."""
    left, top, _, bottom = bounds(shapes)
    k = height / (bottom - top)
    return [(ink, [[((px - left) * k + x, (py - top) * k + y) for px, py in polygon] for polygon in polygons])
            for ink, polygons in shapes]


def centred(shapes, width, height):
    left, top, right, bottom = bounds(shapes)
    dx, dy = (width - left - right) / 2, (height - top - bottom) / 2
    return [(ink, [[(x + dx, y + dy) for x, y in polygon] for polygon in polygons]) for ink, polygons in shapes]


def lockup(name, width, height, size):
    """The picture and the name beside it, in the middle. size: height of the picture."""
    picture = fit(mark(), 0, 0, size)
    text = fit(word(name), 0, 0, size * 0.57)
    text = fit(text, size * 1.26, size * 0.215, size * 0.57)
    wide = bounds(picture + text)[2]
    if wide > width * 0.88:
        return lockup(name, width, height, size * width * 0.88 / wide)
    return centred(picture + text, width, height)


SAMPLES = 8


def _coverage(polygons, width, y):
    """How much of each pixel of row y is inside, 0..1. The edges are exact across, sampled down."""
    row, edges = [0.0] * width, []
    for polygon in polygons:
        for (x1, y1), (x2, y2) in zip(polygon, polygon[1:] + polygon[:1]):
            if y1 != y2 and min(y1, y2) < y + 1 and max(y1, y2) > y:
                edges.append((x1, y1, x2, y2))
    for sample in range(SAMPLES if edges else 0):
        at = y + (sample + 0.5) / SAMPLES
        crossings = sorted((x1 + (at - y1) * (x2 - x1) / (y2 - y1), 1 if y2 > y1 else -1)
                           for x1, y1, x2, y2 in edges if min(y1, y2) <= at < max(y1, y2))
        winding = 0
        for index, (x, direction) in enumerate(crossings):
            if winding == 0:
                start = x
            winding += direction
            if winding == 0:
                low, high = max(0.0, start), min(float(width), x)
                for px in range(int(low), min(width, math.ceil(high))):
                    row[px] += max(0.0, min(high, px + 1) - max(low, px)) / SAMPLES
    return row


def render(width, height, shapes, background=NIGHT):
    """RGBA rows. background None is transparent."""
    rows = []
    for y in range(height):
        row = [[*(background or (0, 0, 0)), 1.0 if background else 0.0] for _ in range(width)]
        for ink, polygons in shapes:
            for px, cover in enumerate(_coverage(polygons, width, y)):
                if cover > 0:
                    r, g, b, a = row[px]
                    total = cover + a * (1 - cover)
                    row[px] = [(i * cover + c * a * (1 - cover)) / total for i, c in zip(ink, (r, g, b))] + [total]
        rows.append(bytes(round(v) for r, g, b, a in row for v in (r, g, b, min(1.0, a) * 255)))
    return rows


def png(width, height, shapes, background=NIGHT):
    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data)))
    raw = b"".join(b"\0" + row for row in render(width, height, shapes, background))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def icon(size):
    """The launcher's icon."""
    return png(size, size, centred(fit(mark(), 0, 0, size * 0.66), size, size))


def splash(name):
    return png(1920, 1080, lockup(name, 1920, 1080, 210))


def setup_picture():
    return png(128, 128, centred(fit(mark(), 0, 0, 120), 128, 128), None)


def initial(name, size, white=False):
    """The square icon inside the app and in notifications."""
    shapes = fit([(WHITE if white else ACCENT, word(name[0])[0][1])], 0, 0, size * (0.8 if white else 0.5))
    return png(size, size, centred(shapes, size, size), None if white else NIGHT)


def banner(width, height, name):
    """The launcher's banner."""
    return png(width, height, lockup(name, width, height, height * 0.34))


def title(width, height, name, size, background=NIGHT):
    """The name alone, in the middle."""
    shapes = fit(word(name), 0, 0, size)
    wide = bounds(shapes)[2]
    if wide > width * 0.88:
        shapes = fit(shapes, 0, 0, size * width * 0.88 / wide)
    return png(width, height, centred(shapes, width, height), background)


def _vector(monochrome=False):
    """The picture as an Android vector, inside the 66 dp adaptive icon safe zone."""
    paths = [f'    <path android:fillColor="#FF{bytes(WHITE if monochrome else ink).hex().upper()}" '
             f'android:pathData="{data}" />' for ink, data in read_svg(LOGO / "mark.svg")[1]]
    return ('<vector xmlns:android="http://schemas.android.com/apk/res/android"\n'
            '    android:width="108dp" android:height="108dp"\n'
            '    android:viewportWidth="512" android:viewportHeight="512">\n'
            '  <group android:scaleX="0.82" android:scaleY="0.82" android:pivotX="256" android:pivotY="256">\n'
            + "\n".join(paths) + "\n  </group>\n</vector>\n").encode()


BACKGROUND_XML = ('<shape xmlns:android="http://schemas.android.com/apk/res/android">\n'
                  '  <solid android:color="#FF%s" />\n</shape>\n' % bytes(NIGHT).hex().upper()).encode()


PROGRESS_XML = """<layer-list xmlns:android="http://schemas.android.com/apk/res/android">
  <item android:id="@android:id/background">
    <shape><corners android:radius="5dp" /><solid android:color="#FF%s" /></shape>
  </item>
  <item android:id="@android:id/progress">
    <clip><shape><corners android:radius="5dp" /><solid android:color="#FF%s" /></shape></clip>
  </item>
</layer-list>
""" % (bytes(TILE).hex().upper(), bytes(ACCENT).hex().upper())


def files(name):
    """Relative path -> producer, for everything drawn under distro/branding."""
    res = {f"res/mipmap-{density}/ic_launcher.png": (lambda s=size: icon(s))
           for density, size in (("ldpi", 36), ("mdpi", 48), ("hdpi", 72), ("xhdpi", 96),
                                 ("xxhdpi", 144), ("xxxhdpi", 192))}
    res.update({
        "res/mipmap-xhdpi/banner.png": lambda: banner(320, 180, name),
        "res/drawable/ic_recommendation_80dp.png": lambda: initial(name, 80),
        "res/drawable/notif_icon.png": lambda: initial(name, 36, True),
        "res/drawable/applaunch_screen.png": lambda: splash(name),
        "res/drawable/ic_launcher_foreground.xml": _vector,
        "res/drawable/ic_monochrome_foreground.xml": lambda: _vector(True),
        "res/drawable/ic_launcher_background.xml": lambda: BACKGROUND_XML,
        "res/drawable/progresscolor.xml": lambda: PROGRESS_XML.encode(),  # while the first start unpacks files
        "assets/media/splash.png": lambda: splash(name),
        "assets/media/applaunch_screen.png": lambda: splash(name),
        "assets/media/banner.png": lambda: title(320, 180, name, 36),
        "assets/media/vendor_logo.png": lambda: title(465, 128, name, 60, None),
        "assets/media/vendor_icon.png": lambda: initial(name, 128, True),
        "addon-mark.png": setup_picture,
        "addon-icon.png": lambda: initial(name, 256),
    })
    for size in (16, 32, 48, 80, 120, 256):
        res[f"assets/media/icon{size}x{size}.png"] = lambda s=size: initial(name, s)
    return res


def write_all(name, out, log=print):
    screen = None
    for relative, produce in files(name).items():
        path = Path(out) / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        if relative.endswith(("splash.png", "applaunch_screen.png")):
            screen = data = screen or produce()
        else:
            data = produce()
        path.write_bytes(data)
        log(f"{relative} {len(data)}")
    (Path(out) / "NAME").write_text(name + "\n", "utf-8")


# Drawn files that belong inside our own add-ons: path under addons/ -> name in files()
IN_ADDONS = {
    "service.lantern.setup/resources/icon.png": "addon-icon.png",
    "plugin.video.lantern.tv/resources/icon.png": "addon-icon.png",
    "service.lantern.setup/resources/skins/default/media/lantern-mark.png": "addon-mark.png",
}

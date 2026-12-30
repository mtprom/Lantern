#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Draws the soft shapes behind the home screen. Run: tools/home_art.py (needs Pillow and numpy)

Every texture is white with only its transparency varying, so the colour themes in
distro/overlay/addons/skin.estuary/colors tint them and one set of files serves all themes.
"""
from pathlib import Path

import numpy as np
from PIL import Image

OUT = Path(__file__).resolve().parent.parent / "distro/overlay/addons/skin.estuary/media/lantern"


def save(name, alpha):
    alpha = np.clip(alpha, 0, 1)
    noise = np.random.default_rng(1).random(alpha.shape) - 0.5  # hides the steps of slow gradients
    level = np.clip(alpha * 255 + noise * (alpha > 0) * (alpha < 1), 0, 255).round().astype("uint8")
    white = np.full_like(level, 255)
    Image.fromarray(np.dstack([white, white, white, level])).save(OUT / name, optimize=True)


def smooth(t):
    t = np.clip(t, 0, 1)
    return t * t * (3 - 2 * t)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    y, x = np.mgrid[0:270, 0:480] / np.array([269, 479]).reshape(2, 1, 1)
    # Light behind the empty page and behind titles without a picture.
    save("glow.png", np.exp(-(((x - .80) * 1.78) ** 2 + (y - .20) ** 2) / .28) * .62)
    # Laid over the picture: dark on the left for the text, dark at the top for the menu, solid where the rows are.
    left = 1 - smooth((x - .08) / .62) * .9
    low = smooth((y - .30) / .36)
    top = (1 - smooth(y / .22)) * .75
    save("shade.png", 1 - (1 - left * .94) * (1 - low) * (1 - top))
    save("fade.png", smooth(np.linspace(0, 1, 64).reshape(64, 1).repeat(8, 1)) * .88)
    yy, xx = np.mgrid[0:64, 0:64] + .5
    dx = np.maximum(np.maximum(16 - xx, xx - 48), 0)
    dy = np.maximum(np.maximum(16 - yy, yy - 48), 0)
    save("corners.png", np.hypot(dx, dy) - 15.5)
    line = np.zeros((84, 100))
    line[78:83, 48:52] = 1
    save("line.png", line)  # under a menu word: stretched only in the middle
    save("white.png", np.ones((8, 8)))


main()

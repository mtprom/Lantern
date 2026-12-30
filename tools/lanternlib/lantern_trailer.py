# SPDX-License-Identifier: GPL-3.0-or-later
"""Lantern replacement for Umbrella's trailer entry points, December 2026."""

import re
from urllib.parse import parse_qs, quote_plus, urlsplit

from resources.lib.modules import control


def public_link(name, year, url):
    """Only pass a public YouTube link to Android, never an arbitrary source URL."""
    video = url or ""
    parsed = urlsplit(video)
    if parsed.hostname in ("youtube.com", "www.youtube.com", "m.youtube.com"):
        video = parse_qs(parsed.query).get("v", [""])[0]
    elif parsed.hostname == "youtu.be":
        video = parsed.path.strip("/")
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", video):
        return "https://www.youtube.com/watch?v=" + video
    query = " ".join(str(s) for s in (name, year, "official trailer") if s)
    return "https://www.youtube.com/results?search_query=" + quote_plus(query)


class Trailer:
    def play(self, type="", name="", year="", url="", imdb="", windowedtrailer=0):
        target = public_link(name, year, url)
        control.execute('StartAndroidActivity(,android.intent.action.VIEW,,"%s")' % target)

    playContext = play
    worker = play

    def play_select(self, type, name, year, windowedtrailer=0):
        self.play(type, name, year)

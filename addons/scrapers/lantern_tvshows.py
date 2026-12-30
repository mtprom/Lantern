# SPDX-License-Identifier: GPL-3.0-or-later
"""Entry point of metadata.lantern.tvshows: Kodi's TMDB series scraper, with the file names as the last resort. Added by Lantern.

The original answers through xbmcplugin, so it gets an object of the same name that looks at each answer before it goes to Kodi.
"""
import json
import sys
from urllib.parse import parse_qsl

import xbmcgui
import xbmcplugin

from lantern_fallback import NAME, PENDING, UNMATCHED, Online, episodes_of, ids_of, ours, pack, unpack
from lib import log, scraper
from lib.api import tmdb
from lib.config import get_settings


class Answers:
    """xbmcplugin for the original: on_item(url, item) may change or drop an entry, on_end adds what is missing."""

    def __init__(self, on_item=lambda url, item: url, on_end=lambda: None, on_fail=lambda: False):
        self.on_item, self.on_end, self.on_fail = on_item, on_end, on_fail

    def addDirectoryItem(self, handle, url, listitem, isFolder=False):
        url = self.on_item(url, listitem)
        return url is None or xbmcplugin.addDirectoryItem(handle, url, listitem, isFolder)

    def endOfDirectory(self, handle):
        self.on_end()
        xbmcplugin.endOfDirectory(handle)

    def setResolvedUrl(self, handle, succeeded, listitem):
        if succeeded or not self.on_fail():
            xbmcplugin.setResolvedUrl(handle, succeeded, listitem)


def original(handle, action, params, answers):
    scraper.xbmcplugin = answers
    scraper.run_action(handle, action, params)


def why(online):
    return PENDING if online.failed else UNMATCHED


def find(handle, params, online):
    name, seen = pack(params["title"], params.get("year")), []

    def on_item(url, item):
        seen.append(url)
        return json.dumps({"tmdb": url, NAME: name})

    def on_end():
        if not seen:
            log.info("%s: using the folder name for '%s'" % (
                "TMDB did not answer (%s)" % online.reason if online.failed else "not on TMDB", params["title"]))
            xbmcplugin.addDirectoryItem(handle, json.dumps({why(online): name}), xbmcgui.ListItem(params["title"], offscreen=True), True)
    original(handle, "find", params, Answers(on_item, on_end))


def show_from_name(handle, kind, name):
    title, year = unpack(name)
    item = xbmcgui.ListItem(title, offscreen=True)
    tag = item.getVideoInfoTag()
    tag.setMediaType("tvshow")
    tag.setTitle(title)
    tag.setTvShowTitle(title)
    if year:
        tag.setYear(int(year))
        tag.setPremiered(year + "-01-01")  # Kodi keeps no year for a show, only this date
    tag.setUniqueIDs({kind: name}, kind)  # equal for equal names, so that a show in two folders is one show
    tag.setEpisodeGuide(json.dumps({kind: name}))
    xbmcplugin.setResolvedUrl(handle, True, item)
    return True


def search_again(handle, name, params):
    """The best TMDB id for a show that was added under its folder name, or None."""
    title, year = unpack(name)
    found = []
    quiet = Answers(lambda url, item: found.append(url))
    quiet.endOfDirectory = lambda handle: None
    original(handle, "find", {**params, "title": title, "year": year}, quiet)
    return found[0] if found else None


def details(handle, params, online):
    refresh = bool(params.get("uniqueIDs"))
    ids = ids_of(params.get("uniqueIDs") or params.get("url"))
    mark, name = ours(ids), ids.get(NAME)
    if mark and not refresh:
        return show_from_name(handle, *mark)
    if mark:
        name, show = mark[1], search_again(handle, mark[1], params)
        if online.failed:
            return xbmcplugin.setResolvedUrl(handle, False, xbmcgui.ListItem(offscreen=True))  # Kodi keeps what it has
        if show is None:
            return show_from_name(handle, UNMATCHED, name)
        params = {**params, "url": show, "uniqueIDs": ""}
    elif ids.get("tmdb") and not refresh:
        params = {**params, "url": ids["tmdb"]}
    return original(handle, "getdetails", params, Answers(
        on_fail=lambda: bool(name) and not refresh and show_from_name(handle, PENDING, name)))


def episode_list(handle, params, online):
    guide = ids_of(params.get("url"))
    mark, seen, dates = ours(guide), set(), set()

    def on_item(url, item):
        tag = item.getVideoInfoTag()
        seen.add((tag.getSeason(), tag.getEpisode()))
        dates.add(tag.getFirstAiredAsW3C()[:10])
        return url

    def on_end():
        """Files that the list does not cover. Kodi would leave them out without a word."""
        kind, value = mark or ("tmdb", str(guide.get("tmdb", "")))
        state = mark[0] if mark else why(online)
        for key, episode in sorted(episodes_of(kind, value).items()):
            if key in seen or episode.date and episode.date in dates:
                continue
            title = episode.title or "Episode %d" % episode.number
            item = xbmcgui.ListItem(title, offscreen=True)
            tag = item.getVideoInfoTag()
            tag.setMediaType("episode")
            tag.setSeason(episode.season)
            tag.setEpisode(episode.number)
            tag.setTitle(title)
            tag.setFirstAired(episode.date)
            xbmcplugin.addDirectoryItem(handle, json.dumps({state: "%dx%d" % key, "title": title, "date": episode.date}), item, False)
    answers = Answers(on_item, on_end)
    if mark:
        answers.endOfDirectory(handle)
    else:
        original(handle, "getepisodelist", params, answers)


def episode_details(handle, params):
    known = ids_of(params.get("url"))
    mark = ours(known)
    if not mark:
        original(handle, "getepisodedetails", params, Answers())
        return
    item = xbmcgui.ListItem(known["title"], offscreen=True)
    tag = item.getVideoInfoTag()
    tag.setMediaType("episode")
    tag.setTitle(known["title"])
    tag.setFirstAired(known["date"])
    tag.setUniqueIDs(dict([mark]), mark[0])
    xbmcplugin.setResolvedUrl(handle, True, item)


def main():
    handle, params = int(sys.argv[1]), dict(parse_qsl(sys.argv[2].lstrip("?")))
    action, online = params.get("action"), Online()
    tmdb.urlopen = online.urlopen
    log.init(get_settings().get("verbose_log", False))
    if action == "find" and params.get("title"):
        find(handle, params, online)
    elif action == "getdetails":
        details(handle, params, online)
    elif action == "getepisodelist":
        episode_list(handle, params, online)
    elif action == "getepisodedetails":
        episode_details(handle, params)
    elif action == "getartwork" and "|" in params.get("id", ""):
        xbmcplugin.setResolvedUrl(handle, False, xbmcgui.ListItem(offscreen=True))  # no real id, so no pictures
    elif action:
        original(handle, action, params, xbmcplugin)
    else:
        xbmcplugin.endOfDirectory(handle)


if __name__ == "__main__":
    main()

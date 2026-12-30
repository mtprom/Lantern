# SPDX-License-Identifier: GPL-2.0-or-later
"""Entry point of metadata.lantern.movies: Kodi's TMDB film scraper, with the file name as the last resort. Added by Lantern."""
import json
import sys
import uuid

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin

import scraper
from lantern_fallback import NAME, PENDING, UNMATCHED, Online, ids_of, ours, pack, unpack
from lib.tmdbscraper import api_utils
from scraper_config import PathSpecificSettings
from scraper_datahelper import get_params


def search(title, year, settings, online):
    """What TMDB finds, trying what the original tries and what Kodi would try after it. Empty also if TMDB did not answer."""
    api = scraper.get_tmdb_scraper(settings)
    names = [scraper._strip_trailing_article(title)]
    if "-" in title:
        names.append(names[0].replace("-", " "))
    years = [year, str(int(year) - 1), str(int(year) + 1), None] if year else [None]
    for name in names:
        for each in years:
            try:
                results = api.search(name, each)
            except Exception as err:  # the original does not expect an answer that is cut short or not JSON
                scraper.log("search failed: %s" % type(err).__name__, xbmc.LOGWARNING)
                online.failed, online.reason = True, type(err).__name__
                return []
            if online.failed:
                return []
            if results and "error" not in results:
                return results
    return []


def find(handle, title, year, settings, online):
    name = pack(title, year)
    results = search(title, year, settings, online)
    for movie in results:
        ids = {"tmdb": str(movie["id"]), NAME: name}  # the name helps out if the details cannot be read
        xbmcplugin.addDirectoryItem(handle, json.dumps(ids), scraper._searchresult_to_listitem(movie), True)
    if not results:
        kind = PENDING if online.failed else UNMATCHED
        scraper.log("%s: using the file name for '%s'" % (
            "TMDB did not answer (%s)" % online.reason if online.failed else "not on TMDB", title), xbmc.LOGINFO)
        item = xbmcgui.ListItem(title, offscreen=True)
        xbmcplugin.addDirectoryItem(handle, json.dumps({kind: name}), item, True)


def details_from_name(handle, kind, name):
    title, year = unpack(name)
    item = xbmcgui.ListItem(title, offscreen=True)
    tag = item.getVideoInfoTag()
    tag.setTitle(title)
    if year:
        tag.setYear(int(year))
    # Different for every file: Kodi merges films with equal ids into versions of one film, and "holiday.mkv" can be many films.
    tag.setUniqueIDs({kind: "%s|%s" % (pack(title, year), uuid.uuid4().hex[:8])}, kind)
    xbmcplugin.setResolvedUrl(handle, True, item)


def details(handle, params, settings, online):
    """True if an answer was given. With uniqueIDs Kodi refreshes something that is in the library already."""
    refresh = bool(params.get("uniqueIDs"))
    ids = ids_of(params.get("uniqueIDs") or params.get("url"))
    mark = ours(ids)
    name = mark[1].rsplit("|", 1)[0] if mark and refresh else mark[1] if mark else ids.get(NAME)
    if mark:
        if not refresh:
            details_from_name(handle, *mark)
            return True
        results = search(*unpack(name), settings, online)
        if online.failed:
            return False  # Kodi keeps what it has
        if not results:
            details_from_name(handle, UNMATCHED, name)
            return True
        ids = {"tmdb": str(results[0]["id"])}
    ids.pop(NAME, None)
    try:
        if scraper.get_details(ids, handle, settings, fail_silently=True):
            return True
    except Exception as err:
        scraper.log("details failed: %s: %s" % (type(err).__name__, err), xbmc.LOGWARNING)
    if refresh or not name:
        return False
    details_from_name(handle, PENDING, name)
    return True


def run():
    params = get_params(sys.argv[1:])
    handle, action = params["handle"], params.get("action")
    online = Online()
    api_utils.urlopen = online.urlopen
    scraper.ADDON_SETTINGS = xbmcaddon.Addon()
    settings = scraper.ADDON_SETTINGS
    if params.get("pathSettings"):
        settings = PathSpecificSettings(json.loads(params["pathSettings"]), lambda text: scraper.log(text, xbmc.LOGWARNING))
    if action == "find" and params.get("title"):
        find(handle, params["title"], params.get("year"), settings, online)
    elif action == "getdetails" and details(handle, params, settings, online):
        return
    elif action == "NfoUrl" and "nfo" in params:
        scraper.find_uniqueids_in_nfo(params["nfo"], handle)
    xbmcplugin.endOfDirectory(handle)


if __name__ == "__main__":
    run()

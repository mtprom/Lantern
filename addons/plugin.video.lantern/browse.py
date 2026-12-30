"""Kodi entry points and remote-controlled screens for the Lantern catalog."""
import json
import time
import uuid
from urllib.parse import parse_qsl, urlencode

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin
import xbmcvfs

from catalog import (CATEGORIES, ENGINE, HOME, Cache, choices, combine, identity, key, link,
                     matches, playback, summary)

HOME_WINDOW = xbmcgui.Window(10000)
ADDON = xbmcaddon.Addon("plugin.video.lantern")
ENGINE_ADDON = xbmcaddon.Addon("plugin.video.umbrella")
MONITOR = xbmc.Monitor()
DIALOG = xbmcgui.Dialog()
MAIN = ADDON.getAddonInfo("path")
FILTERS = {"genre": "Genre", "year": "Year", "service": "Streaming service", "language": "Language"}
PERSONAL = (("Watchlist", "watchlist"), ("Continue Watching", "progress"),
            ("Next Episodes", "next"), ("History", "history"), ("My Trakt Lists", "personal"),
            ("Liked Lists", "liked"), ("Recommended Movies", "recommend_movies"),
            ("Recommended Shows", "recommend_shows"))


def call(request):
    ticket = "ln.data." + uuid.uuid4().hex
    HOME_WINDOW.setProperty(ticket, json.dumps(request))
    HOME_WINDOW.setProperty(ticket + ".waiting", "1")
    try:
        xbmc.executebuiltin("RunPlugin(%saction=lantern_data&ticket=%s)" % (ENGINE, ticket))
        end = time.monotonic() + 29
        while time.monotonic() < end and not MONITOR.waitForAbort(0.06):
            response = HOME_WINDOW.getProperty(ticket + ".result")
            if response:
                reply = json.loads(response)
                if "error" in reply:
                    raise RuntimeError("Catalog unavailable")
                return reply["result"]
        raise TimeoutError()
    finally:
        for suffix in (".waiting", ".result", ""):
            HOME_WINDOW.clearProperty(ticket + suffix)


def tile(item, episode_grid=False):
    label = item["title"]
    if item["kind"] == "episode":
        label = "%s  •  S%02d E%02d  •  %s" % (item["tvshowtitle"], int(item["season"]),
                                               int(item["episode"]), label)
    if episode_grid:
        progress = "   •   %.0f%%" % item["percent"] if item.get("percent") else ""
        label = "E%02d%s   %s" % (int(item["episode"]), progress, item["title"])
    li = xbmcgui.ListItem(label=label, label2=summary(item), offscreen=True)
    li.setArt({k: item[k] for k in ("poster", "thumb", "fanart") if item.get(k)})
    if episode_grid:
        li.setArt({"thumb": item.get("thumb") or item.get("fanart") or item.get("poster", "")})
    if "tmdb" not in item:
        return li
    tag = li.getVideoInfoTag()
    tag.setMediaType("tvshow" if item["kind"] == "tv" else item["kind"])
    tag.setTitle(item["title"])
    tag.setPlot(item.get("plot") or "")
    if item.get("rating"):
        tag.setRating(float(item["rating"]))
    if item.get("year") and str(item["year"]).isdigit():
        tag.setYear(int(item["year"]))
    if item["kind"] == "episode":
        tag.setTvShowTitle(item["tvshowtitle"])
        tag.setSeason(int(item["season"]))
        tag.setEpisode(int(item["episode"]))
    if item.get("genre"):
        tag.setGenres(item["genre"])
    elif item.get("genres"):
        names = choices(item["kind"])["genre"]
        tag.setGenres([names[g] for g in item["genres"] if g in names])
    duration = int(item.get("duration") or 0)
    percent = round(float(item.get("percent") or 0))
    if duration:
        tag.setDuration(duration)
        if percent:
            tag.setResumePoint(duration * percent / 100.0, float(duration))
            li.setProperty("left", "%d min left" % max(1, round(duration * (100-percent) / 6000)))
    tag.setPlaycount(int(bool(item.get("watched"))))
    li.setProperty("key", key(item))
    li.setProperty("percent", str(percent))
    li.setProperty("path", link(item, "play"))
    li.setProperty("details", link(item))
    return li


class Screen(xbmcgui.WindowXMLDialog):
    """Only collect clicks here. Run requests outside Kodi's UI callbacks."""
    def onInit(self):
        for prop, value in self.props.items():
            self.setProperty(prop, value)
        for number, items in self.controls.items():
            control = self.getControl(number)
            control.reset()
            control.addItems([tile(i, self.episode_grid and number == 63) for i in items])
            control.selectItem(min(len(items)-1, self.positions.get(number, 0)))
        self.setFocusId(self.focus)

    def onClick(self, control):
        if control in self.controls:
            self.choice = (control, self.getControl(control).getSelectedPosition())
            self.close()

    def onAction(self, action):
        button = action.getId()
        if button in (10, 92, 216):
            self.close()
        elif self.focus in (51, 52) and button in (3, 4):
            # Direction changes rebind the two visible shelves without creating more windows.
            if button == 3 and self.getFocusId() == 52:
                self.setFocusId(51)
            elif button == 4 and self.getFocusId() == 51:
                self.setFocusId(52)
            elif button == 3 and self.can_up:
                self.choice = ("move", -1)
                self.close()
            elif button == 4 and self.getFocusId() == 52 and self.can_down:
                self.choice = ("move", 1)
                self.close()


def screen(layout, props, controls, focus, positions=None, up=False, down=False):
    window = Screen(layout + ".xml", MAIN, "default", "1080i")
    window.episode_grid = layout == "Episodes"
    window.props, window.controls = props, controls
    window.focus, window.positions = focus, positions or {}
    window.choice, window.can_up, window.can_down = None, up, down
    window.doModal()
    result = window.choice
    del window
    return result


def button(label, command, **fields):
    return dict(title=label, kind="button", command=command, **fields)


class Browser:
    def __init__(self):
        self.authorized = bool(ENGINE_ADDON.getSetting("torboxtoken"))
        self.connected = bool(ENGINE_ADDON.getSetting("trakt.user.token"))
        user = ENGINE_ADDON.getSetting("trakt.user.name") if self.connected else "local"
        self.row_view = False
        self.cache = Cache(xbmcvfs.translatePath(ADDON.getAddonInfo("profile")), user)
        self.exit = False

    def load(self, command, **params):
        def load_request(request):
            if self.row_view:
                return call(request)
            xbmc.executebuiltin("ActivateWindow(busydialognocancel)")
            try:
                return call(request)
            finally:
                xbmc.executebuiltin("Dialog.Close(busydialognocancel)")
        request = dict(params, command=command)
        return self.cache.fetch(request, load_request, MONITOR.waitForAbort,
                                renewed=HOME_WINDOW.getProperty("ln.renew"),
                                played=HOME_WINDOW.getProperty("ln.progress"))

    def home_items(self, feed):
        if feed in HOME:
            kind, source = HOME[feed]
            return self.load("catalog", kind=kind, feed=source)["items"]
        if feed == "watchlist":
            return self.load("personal", feed=feed)["items"] if self.connected else []
        if feed == "next":
            return self.load("next")
        if feed == "continue":
            try:
                progress = self.load("progress")
            except (RuntimeError, TimeoutError):
                progress = []
            try:
                upcoming = self.load("next")
            except (RuntimeError, TimeoutError):
                upcoming = []
            return [i for i in combine(progress, upcoming)
                    if not HOME_WINDOW.getProperty("ln.hide." + key(i))]
        return []

    def row(self, handle, feed):
        self.row_view = True
        items = []
        try:
            items = self.home_items(feed)[:20]
            for item in items:
                xbmcplugin.addDirectoryItem(handle, link(item, "play" if feed == "continue" else "details"),
                                            tile(item), False)
        except (RuntimeError, TimeoutError):
            xbmc.log("Lantern shelf unavailable: " + feed, xbmc.LOGWARNING)
        finally:
            if items:
                HOME_WINDOW.clearProperty("ln.empty." + feed)
            else:
                HOME_WINDOW.setProperty("ln.empty." + feed, "1")
            xbmcplugin.endOfDirectory(handle, cacheToDisc=False)

    def play(self, item, manual=False):
        if not self.authorized:
            if DIALOG.yesno("TorBox", "Connect TorBox to play this title?"):
                self.exit = True
                xbmc.executebuiltin("RunScript(service.lantern.setup,accounts)")
            return
        name = key(item)
        HOME_WINDOW.clearProperty("ln.hide." + name)
        HOME_WINDOW.setProperty("ln.unhide", name)
        self.exit = True
        xbmc.executebuiltin("PlayMedia(%s,resume)" % playback(item, manual))

    def open(self, item):
        if item["kind"] == "list":
            self.grid(item["title"], dict(command="personal", feed="list", owner=item["owner"],
                                          ident=item["ident"]))
        elif item["kind"] != "button":
            self.details(item)

    def details(self, source, play_now=False):
        item = self.load("details", item=identity(source))
        # A live Trakt row can arrive before the background bookmark sync.
        percent = float(source.get("percent") or 0)
        if 0 < percent < 100 and not item.get("resume_seconds"):
            item["percent"] = percent
        item.setdefault("percent", 0)
        if play_now and item["kind"] != "tv":
            self.play(item)
            return
        if self.authorized and item["kind"] != "tv":
            xbmc.executebuiltin("RunPlugin(%s)" % playback(item, prefetch=True))
        position = 0
        while not self.exit:
            actions = []
            if item["kind"] == "tv":
                actions.append(button("Episodes", "seasons"))
            else:
                actions += [button("Resume" if item["percent"] else "Play", "play"),
                            button("Choose source", "choose")]
            actions += [button("Watchlist", "watchlist"), button("Trailer", "trailer"),
                        button("Similar titles", "similar"),
                        button("Mark unwatched" if item["watched"] else "Mark watched", "watched")]
            title = item["title"]
            if item["kind"] == "episode":
                title = item["tvshowtitle"] + "   •   " + title
            result = screen("Details", {"title": title, "plot": item["plot"], "meta": summary(item),
                            "poster": item["poster"], "fanart": item["fanart"],
                            "cast": "   •   ".join(item["cast"])}, {61: actions}, 61, {61: position})
            if not result:
                return
            position = result[1]
            choice = actions[position]["command"]
            if choice in ("play", "choose"):
                self.play(item, choice == "choose")
            elif choice == "seasons":
                self.seasons(item)
            elif choice == "similar":
                self.grid("Similar to " + title, dict(command="catalog", feed="similar",
                          kind="movie" if item["kind"] == "movie" else "tv", tmdb=item["tmdb"]))
            elif choice == "watchlist":
                self.watchlist(item)
            elif choice == "trailer":
                url = ENGINE + urlencode(dict(action="play_Trailer", name=item.get("tvshowtitle", title),
                        url=item.get("trailer", ""), type="movie" if item["kind"] == "movie" else "show", imdb=item["imdb"], year=item["year"]))
                self.exit = True
                xbmc.executebuiltin("RunPlugin(%s)" % url)
            elif choice == "watched":
                mode = {"movie": "Movie", "episode": "Episode", "tv": "TVShow"}[item["kind"]]
                params = {k: item[k] for k in ("imdb", "tmdb", "tvdb", "season", "episode") if k in item}
                params.update(action="playcount_" + mode, name=item.get("tvshowtitle", title),
                              query=4 if item["watched"] else 5)
                xbmc.executebuiltin("RunPlugin(%s%s)" % (ENGINE, urlencode(params)))
                item["watched"] = not item["watched"]
                self.cache.clear_personal()

    def seasons(self, item):
        if not item["seasons"]:
            DIALOG.notification("TV Shows", "No episodes available yet.")
            return
        pos = 0
        while not self.exit:
            pos = DIALOG.select(item["title"], [s[1] for s in item["seasons"]], preselect=pos)
            if pos < 0:
                return
            season, title = item["seasons"][pos]
            self.grid(item["title"] + "   •   " + title, dict(command="episodes", item=item, season=season))

    def watchlist(self, item):
        if not self.connected:
            xbmc.executebuiltin("RunScript(service.lantern.setup,trakt)")
            self.exit = True
            return
        choice = DIALOG.select("Trakt", ["Add to watchlist", "Remove from watchlist"])
        if choice < 0:
            return
        if call(dict(command="watchlist", item=identity(item), remove=bool(choice))):
            self.cache.clear_personal()
            HOME_WINDOW.clearProperty("ln.empty.watchlist")
            HOME_WINDOW.setProperty("ln.refresh", str(time.time_ns()))
            DIALOG.notification("Watchlist", "Removed" if choice else "Added")
        else:
            DIALOG.notification("Watchlist", "No changes made.")

    def filter(self, request, field=None):
        filters = request.setdefault("filters", {})
        options = choices(request["kind"])
        if request["feed"] in ("trending", "watched", "search", "similar"):
            options.pop("service")
        if field is None:
            names = [FILTERS[k] + ("   •   " + values[filters[k]] if k in filters else "")
                     for k, values in options.items()]
            pos = DIALOG.select("Filter", names + ["Clear all filters"])
            if pos < 0:
                return False
            if pos == len(names):
                filters.clear()
                return True
            field = list(options)[pos]
        values = options[field]
        pos = DIALOG.select(FILTERS[field], ["All"] + list(values.values()))
        if pos < 0:
            return False
        if pos == 0:
            filters.pop(field, None)
        else:
            filters[field] = list(values)[pos-1]
        return True

    def grid(self, title, params):
        request = dict(params, page=1)
        index = 0
        while not self.exit:
            result = self.load(**request)
            items = result["items"]
            actions = []
            if request["command"] == "catalog":
                filters = request.get("filters", {})
                items = [i for i in items if matches(i, filters)]
                actions.append(button("Filters" + (" (%d)" % len(filters) if filters else ""), "filters"))
            if request["page"] > 1:
                actions.append(button("Previous page", "previous"))
            if result.get("more"):
                actions.append(button("Next page", "next"))
            if not items:
                actions.append(button("Back", "back"))
            controls = {63: items} if items else {}
            if actions:
                controls[62] = actions
            label = title + ("   •   Page %d" % request["page"] if request["page"] > 1 else "")
            layout = "Episodes" if request["command"] == "episodes" and items else "Grid"
            result = screen(layout, {"title": label, "empty": "" if items else "No matches on this page",
                                     "actions": "1" if actions else ""}, controls,
                            63 if items else 62, {63: index})
            if not result:
                return
            if result[0] == 63:
                index = result[1]
                self.open(items[index])
            else:
                choice = actions[result[1]]["command"]
                if choice == "back":
                    return
                if choice == "filters":
                    if self.filter(request):
                        request["page"] = 1
                else:
                    request["page"] += 1 if choice == "next" else -1
                index = 0

    def search(self):
        while not self.exit:
            recent = self.cache.recent()
            actions = ["New search"] + recent
            if recent:
                actions.append("Clear recent searches")
            if HOME_WINDOW.getProperty("ln.tv") == "1":
                actions.append("Search TV channels")
            index = DIALOG.select("Search", actions) if len(actions) > 1 else 0
            if index < 0:
                return
            if index == 0:
                term = DIALOG.input("Search movies and TV shows").strip()
                if not term:
                    return
            elif index <= len(recent):
                term = recent[index - 1]
            elif actions[index] == "Clear recent searches":
                self.cache.recent("")
                continue
            else:
                xbmc.executebuiltin("ActivateWindow(Videos,plugin://plugin.video.lantern.tv/?do=search,return)")
                return
            self.cache.recent(term)
            pos = DIALOG.select(term, ["Movies & TV shows", "Movies", "TV shows"])
            if pos >= 0:
                self.grid(term, dict(command="catalog", feed="search", term=term,
                                     kind=("multi", "movie", "tv")[pos]))
            if len(actions) == 1:
                return

    def shelf(self, category, kind):
        title, feed = category
        if feed in FILTERS:
            return [button(label, "filter", field=feed, value=value)
                    for value, label in choices(kind)[feed].items()]
        if kind:
            request = dict(command="catalog", kind=kind, feed=feed)
        elif feed == "next":
            return self.load("next")
        elif feed.startswith("recommend_"):
            request = dict(command="personal", kind="movie" if feed.endswith("movies") else "tv",
                           feed="recommendations")
        else:
            request = dict(command="personal", feed=feed)
        try:
            items = self.load(**request)["items"]
        except (RuntimeError, TimeoutError):
            items = []
        return [button("View all", "grid", request=request)] + items

    def shelves(self, action):
        if action == "lists" and not self.connected:
            if DIALOG.yesno("My Lists", "Connect Trakt to see your lists, history and recommendations?"):
                xbmc.executebuiltin("RunScript(service.lantern.setup,trakt)")
            return
        kind = {"movies": "movie", "tvshows": "tv"}.get(action)
        categories = CATEGORIES if kind else PERSONAL
        heading = {"movies": "Movies", "tvshows": "TV Shows", "lists": "My Lists"}[action]
        offset, focus, positions = 0, 51, {}
        while not self.exit:
            props, controls = {"title": heading, "count": "%d – %d   /   %d" %
                               (offset+1, offset+2, len(categories))}, {}
            for number in (51, 52):
                category = categories[offset + number - 51]
                props["row%d" % number] = category[0]
                controls[number] = self.shelf(category, kind) or [button("No titles yet", "empty")]
            result = screen("Shelves", props, controls, focus, positions, offset > 0, offset+2 < len(categories))
            if not result:
                return
            if result[0] == "move":
                offset += result[1]
                focus, positions = (51 if result[1] < 0 else 52), {}
                continue
            focus, index = result
            positions[focus] = index
            selected = controls[focus][index]
            if selected.get("command") == "grid":
                self.grid(props["row%d" % focus], selected["request"])
            elif selected.get("command") == "filter":
                self.grid(selected["title"], dict(command="catalog", kind=kind, feed="popular",
                          filters={selected["field"]: selected["value"]}))
            else:
                self.open(selected)


def main(argv):
    params = dict(parse_qsl(argv[2].lstrip("?")))
    action = params.get("action", "movies")
    browser = Browser()
    try:
        if action == "row":
            browser.row(int(argv[1]), params.get("feed", ""))
        elif action in ("details", "play"):
            browser.details(params, play_now=action == "play")
        elif action == "search":
            browser.search()
        elif action in ("movies", "tvshows", "lists"):
            browser.shelves(action)
    except (RuntimeError, TimeoutError):
        DIALOG.notification("Catalog", "Unable to load titles. Check your connection and try again.")

"""Home navigation and account setup for the streaming build."""
import json
import os
import time
import urllib.request

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

from .state import write_atomic

ENGINE = "plugin.video.umbrella"
PROVIDERS = "script.module.cocoscrapers"
TV = "plugin.video.lantern.tv"
FEEDS = ("continue", "next", "movies", "tvshows", "popular_movies", "popular_tvshows",
         "recent_movies", "watchlist")


def window():
    return xbmcgui.Window(10000)


def refresh(renew=False):
    home = window()
    for feed in FEEDS:
        home.clearProperty("ln.empty." + feed)
    stamp = str(time.time_ns())
    if renew:
        home.setProperty("ln.renew", stamp)
    home.setProperty("ln.refresh", stamp)


def linked(name):
    key = "torboxtoken" if name == "TorBox" else "trakt.user.token"
    return bool(xbmcaddon.Addon(ENGINE).getSetting(key))


def connect(name, revoke=False):
    """Authorization runs in the add-on's interpreter. Only readiness flags cross over."""
    home, monitor = window(), xbmc.Monitor()
    for flag in ("ln.authDone", "ln.authStarted"):
        home.clearProperty(flag)
    action = "lantern_" + ("tb_" if name == "TorBox" else "") + ("revoke" if revoke else "auth")
    xbmc.executebuiltin("RunPlugin(plugin://%s/?action=%s)" % (ENGINE, action))
    start = time.monotonic()
    while not monitor.waitForAbort(0.2):
        if home.getProperty("ln.authDone"):
            refresh()
            return
        limit = 720 if home.getProperty("ln.authStarted") else 30
        if time.monotonic() - start > limit:
            xbmcgui.Dialog().ok(name, "The connection timed out. Try again from Accounts.")
            return


def accounts():
    names = ("TorBox", "Trakt")
    dialog = xbmcgui.Dialog()
    while True:
        choice = dialog.select("Accounts", [name + ("   •   Connected" if linked(name) else "   •   Connect")
                                            for name in names])
        if choice < 0:
            return
        name = names[choice]
        revoke = linked(name)
        if not revoke or dialog.yesno(name, "Disconnect this account on this device?"):
            connect(name, revoke)


def playback():
    engine = xbmcaddon.Addon(ENGINE)
    enabled = engine.getSettingBool("enable.playnext")
    options = ["Play next episode automatically"]
    answer = xbmcgui.Dialog().multiselect("Playback   •   1080p preferred", options,
                                         preselect=[0] if enabled else [])
    if answer is not None:
        engine.setSettingBool("enable.playnext", 0 in answer)


def welcome():
    dialog = xbmcgui.Dialog()
    for name, purpose in (("TorBox", "Connect TorBox to play titles."),
                          ("Trakt", "Connect Trakt to sync your progress, history and lists.")):
        if not linked(name) and dialog.yesno("Welcome" if name == "TorBox" else "Your watch history",
                                             purpose, nolabel="Later", yeslabel="Connect"):
            connect(name)
    if dialog.yesno("Playback", "Prefer 1080p with English subtitles available. Subtitles start off.",
                    nolabel="Continue", yeslabel="Playback options"):
        playback()


def check_update():
    """Only offer complete bundles. A standalone upstream ZIP would remove our integration."""
    dialog = xbmcgui.Dialog()
    try:
        with urllib.request.urlopen("https://api.github.com/repos/mtprom/lantern/releases/latest",
                                    timeout=8) as reply:
            release = json.loads(reply.read(512000))
        latest = release["tag_name"].lstrip("v")
        current = xbmcaddon.Addon("service.lantern.setup").getAddonInfo("version")
        if tuple(map(int, latest.split("."))) > tuple(map(int, current.split("."))):
            dialog.ok("Update available", "Open Downloader and enter[CR]"
                      "https://github.com/mtprom/lantern/releases/latest/download/lantern.apk")
        else:
            dialog.ok("Updates", "No newer bundle is available.")
    except (OSError, ValueError, KeyError, TypeError):
        dialog.ok("Updates", "Could not check for updates. Try again later.")


def settings():
    dialog = xbmcgui.Dialog()
    pick = dialog.select("Settings", ["Accounts", "Playback", "Audio & Subtitles", "Appearance",
                                      "Providers", "Live TV", "Advanced"])
    if pick == 0:
        accounts()
    elif pick == 1:
        playback()
    elif pick == 2:
        xbmc.executebuiltin("ActivateWindow(playersettings)")
    elif pick == 3:
        xbmc.executebuiltin("ActivateWindow(interfacesettings)")
    elif pick == 4:
        xbmcaddon.Addon(PROVIDERS).openSettings()
    elif pick == 5:
        xbmc.executebuiltin("ActivateWindow(Videos,plugin://%s/,return)" % TV)
    elif pick == 6:
        option = dialog.select("Advanced", ["Refresh home", "Check for bundle updates",
                                            "Umbrella", "CocoScrapers", "Kodi settings"])
        if option == 0:
            refresh(renew=True)
        elif option == 1:
            check_update()
        elif option in (2, 3):
            xbmcaddon.Addon(ENGINE if option == 2 else PROVIDERS).openSettings()
        elif option == 4:
            xbmc.executebuiltin("ActivateWindow(Settings)")


class Dashboard:
    def __init__(self, folder):
        self.home = window()
        self.path = os.path.join(folder, "hidden.json")
        try:
            with open(self.path, encoding="utf-8") as source:
                self.hidden = set(json.load(source))
        except (ValueError, TypeError, OSError):
            self.hidden = set()
        for key in self.hidden:
            self.home.setProperty("ln.hide." + key, "1")
        self.tv_due = 0
        self.playing = False

    def hide(self, key, hide=True):
        if not key:
            return
        if hide:
            self.hidden.add(key)
            self.home.setProperty("ln.hide." + key, "1")
        else:
            self.hidden.discard(key)
            self.home.clearProperty("ln.hide." + key)
        write_atomic(self.path, json.dumps(sorted(self.hidden)).encode())
        refresh()

    def tick(self, direction=0):
        if time.monotonic() >= self.tv_due:
            self.tv_due = time.monotonic() + 3
            saved = xbmcvfs.exists("special://profile/addon_data/%s/playlist.json" % TV)
            self.home.setProperty("ln.tv", "1" if saved else "")
        key = self.home.getProperty("ln.unhide")
        if key:
            self.home.clearProperty("ln.unhide")
            if key in self.hidden:
                self.hide(key, False)
        if xbmc.getCondVisibility("Player.HasVideo"):
            self.playing = True
            return
        if not xbmc.getCondVisibility("Window.IsActive(home) + !System.HasModalDialog"):
            return
        if self.playing:
            self.playing = False
            self.home.setProperty("ln.progress", str(time.time_ns()))
            refresh()
        rows = [str(n) for n in range(50, 50 + len(FEEDS))
                if xbmc.getCondVisibility("Integer.IsGreater(Container(%s).NumItems,0)" % n)]
        focus = xbmc.getInfoLabel("System.CurrentControlID")
        if direction and focus in rows:
            index = rows.index(focus) + direction
            target = rows[index] if 0 <= index < len(rows) else ("11" if index < 0 else "9001")
            xbmc.executebuiltin("SetFocus(%s)" % target)
            return
        row = self.home.getProperty("row")
        first = rows[0] if rows else ""
        if row not in rows or (focus not in rows and first != self.home.getProperty("first")):
            self.home.setProperty("row", first)
        self.home.setProperty("first", first)
        if (focus in ("", "0") or (focus == "15" and rows) or
                (focus in ("11", "12") and not rows) or
                (focus.isdigit() and 50 <= int(focus) <= 57 and focus not in rows)):
            xbmc.executebuiltin("SetFocus(%s)" % ("11" if rows else "15"))

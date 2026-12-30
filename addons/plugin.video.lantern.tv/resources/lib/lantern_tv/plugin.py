"""The Live TV folder: its lists, its menus, and playing a channel. The only module that uses Kodi.

plugin:// addresses hold ids only, because Kodi writes them to its log and its database.
"""
import os
import sys
import traceback
from urllib.parse import parse_qsl, urlencode

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin
import xbmcvfs

from . import fetch, m3u
from .store import Store

ADDON_ID = "plugin.video.lantern.tv"
ROOT = "plugin://%s/" % ADDON_ID
PAGE = 500
PROBLEMS = {"unreachable": 30040, "login": 30041, "notfound": 30042, "tls": 30043, "playlist": 30044, "big": 30045,
            "other": 30046, "file": 30047}


def log(message, level=xbmc.LOGINFO):
    xbmc.log("[%s] %s" % (ADDON_ID, message), level)


def link(**query):
    return ROOT + ("?" + urlencode(query) if query else "")


class Plugin:
    def __init__(self, handle):
        self.handle = handle
        self.addon = xbmcaddon.Addon(ADDON_ID)
        self.store = Store(xbmcvfs.translatePath(self.addon.getAddonInfo("profile")))
        self.monitor = xbmc.Monitor()

    def text(self, ident, *values):
        out = self.addon.getLocalizedString(ident)
        return out.format(*values) if values else out

    def notify(self, message):
        xbmcgui.Dialog().notification(self.text(30000), message, time=6000)

    # Reading the playlist

    def read(self, address):
        """Read the playlist and save its channels. Raises FetchError."""
        def use(stream, base):
            try:
                found = m3u.parse(stream, base, self.text(30020), m3u.secrets(address) if web else ())
                self.store.save_channels(address, found)
            except m3u.IsStream:
                if not web:
                    raise fetch.FetchError("playlist") from None
                name = self.text(30021)
                self.store.save_channels(address, [m3u.Channel(m3u.digest("stream"), name, (), "", address, ())])
            except m3u.NotPlaylist:
                raise fetch.FetchError("playlist") from None
        web = address.startswith(("http://", "https://"))
        stopped = self.monitor.abortRequested
        if web:
            fetch.web(address, xbmc.getUserAgent(), use, stopped)
        else:
            file = xbmcvfs.File(address)
            try:
                if not file.size():
                    raise fetch.FetchError("file")
                file.read = lambda size: bytes(file.readBytes(size))
                folder = address[:max(address.rfind("/"), address.rfind("\\")) + 1]
                fetch.read(file, lambda stream: use(stream, folder), stopped=stopped)
            finally:
                file.close()

    def channels(self):
        """The list to show, or None after saying why there is none."""
        address = self.store.address()
        saved = self.store.channels(address)
        if saved and not saved.due:
            return saved
        try:
            self.read(address)
        except fetch.FetchError as err:
            log("the playlist could not be read: " + err.kind, xbmc.LOGWARNING)
            if not saved:
                self.notify(self.text(PROBLEMS[err.kind]))
                return None
            saved.failed()
            self.notify(self.text(30030))
            return saved
        if saved:
            saved.close()
        return self.store.channels(address)

    # Lists

    def item(self, label, icon="", art="", folder=False, playable=False, **query):
        item = xbmcgui.ListItem(label, offscreen=True)
        item.setArt({"icon": art or icon, "thumb": art or icon})
        if playable:
            item.setProperty("IsPlayable", "true")
            item.setProperty("IsLive", "true")
            item.getVideoInfoTag().setTitle(label)
        elif not folder:
            item.setProperty("IsPlayable", "false")
        return link(**query), item, folder

    def finish(self, items, title="", content=""):
        xbmcplugin.addDirectoryItems(self.handle, items, len(items))
        if title:
            xbmcplugin.setPluginCategory(self.handle, title)
        if content:
            xbmcplugin.setContent(self.handle, content)
        xbmcplugin.addSortMethod(self.handle, xbmcplugin.SORT_METHOD_UNSORTED)
        xbmcplugin.endOfDirectory(self.handle, True, False, False)

    def ways(self):
        """How to give the add-on a playlist: [(label, icon, action)]"""
        return [(self.text(30001), "DefaultNetwork.png", "phone"), (self.text(30002), "DefaultAddSource.png", "type"),
                (self.text(30003), "DefaultFolder.png", "file")]

    def root(self):
        if not self.store.address():
            self.finish([self.item(label, icon, do=action) for label, icon, action in self.ways()], self.text(30000))
            return
        saved = self.channels()
        items, manage = [], [
            self.item(self.text(30006), "DefaultAddonsUpdates.png", do="refresh"),
            self.item(self.text(30007), "DefaultAddSource.png", do="change"),
            self.item(self.text(30008), "DefaultIconError.png", do="forget")]
        if saved:
            groups = saved.groups()
            items.append(self.item(self.text(30005), "DefaultPVRSearch.png", do="search"))
            if len(groups) > 1:
                items.append(self.item(self.text(30004, saved.total), "DefaultPVRChannels.png", folder=True, do="all"))
                items += [self.item("%s (%d)" % (name or self.text(30022), count), "DefaultFolder.png", folder=True,
                                    do="group", id=ident) for ident, name, count in groups]
            else:
                items += self.rows(saved, 0, "all")
            saved.close()
        self.finish(items + manage, self.text(30000))

    def rows(self, saved, start, do, group=None, words=None):
        total, found = saved.page(start, PAGE, group, words)
        items = [self.item(name, "DefaultPVRChannels.png", art, playable=True, do="play", id=ident) for ident, name, art in found]
        if start + PAGE < total:
            more = {"do": do, "from": start + PAGE}
            if group is not None:
                more["id"] = group
            if words is not None:
                more["words"] = words
            items.append(self.item(self.text(30009, start + PAGE + 1, min(total, start + 2 * PAGE), total),
                                   "DefaultFolder.png", folder=True, **more))
        return items

    def listing(self, do, query):
        saved = self.channels() if self.store.address() else None
        if not saved:
            xbmcplugin.endOfDirectory(self.handle, False)
            return
        start = int(query.get("from", 0))
        group, words = query.get("id"), query.get("words")
        items = self.rows(saved, max(0, start), do, group if do == "group" else None, words if do == "find" else None)
        title = self.text(30004, saved.total)
        if do == "group":
            title = next((name or self.text(30022) for ident, name, _ in saved.groups() if ident == group), "")
        elif do == "find":
            title = words
        saved.close()
        self.finish(items, title, "videos")

    def search(self):
        words = " ".join(xbmcgui.Dialog().input(self.text(30005)).split())
        if not words:
            return
        saved = self.channels()
        if not saved:
            return
        total, _ = saved.page(0, 1, words=words)
        saved.close()
        if total:
            xbmc.executebuiltin("Container.Update(%s)" % link(do="find", words=words))
        else:
            self.notify(self.text(30031, m3u.plain(words, 40)))

    # Playing

    def play(self, ident):
        address = self.store.address()
        saved = self.store.channels(address) if address else None
        found = saved.get(ident) if saved else None
        if not found:
            self.notify(self.text(30032))
            xbmcplugin.setResolvedUrl(self.handle, False, xbmcgui.ListItem())
            return
        name, art, url, headers = found
        saved.close()
        kind = ""
        if url.startswith(("http://", "https://")):
            try:
                kind = fetch.content_type(url, headers, xbmc.getUserAgent())
            except fetch.FetchError as err:
                log("the channel does not answer: " + err.kind, xbmc.LOGWARNING)
                self.notify(self.text(30033, name))
                xbmcplugin.setResolvedUrl(self.handle, False, xbmcgui.ListItem())
                return
        item = xbmcgui.ListItem(name, path=m3u.with_headers(url, headers), offscreen=True)
        item.setArt({"icon": art, "thumb": art})
        item.getVideoInfoTag().setTitle(name)
        item.setProperty("IsLive", "true")
        item.setProperty("no-ext-subs-scan", "true")  # Kodi would look for subtitle files next to the stream, and log it
        item.setContentLookup(False)  # we have just looked
        if kind:
            item.setMimeType(kind)
        xbmcplugin.setResolvedUrl(self.handle, True, item)

    # Menus

    def change(self):
        ways = self.ways()
        pick = xbmcgui.Dialog().select(self.text(30007), [label for label, _, _ in ways])
        if pick >= 0:
            getattr(self, "by_" + ways[pick][2])()

    def by_phone(self):
        """The setup screen has a page for phones, which writes the address where Store.address() finds it."""
        xbmc.executebuiltin("RunScript(service.lantern.setup)")

    def by_type(self):
        typed = "http://"
        while True:
            typed = xbmcgui.Dialog().input(self.text(30010), typed).strip()
            if typed in ("", "http://", "https://"):
                return
            address = m3u.web_address(typed if "://" in typed else "http://" + typed)
            if not address:
                xbmcgui.Dialog().ok(self.text(30000), self.text(30048))
            elif self.take(address):
                return

    def by_file(self):
        path = xbmcgui.Dialog().browse(1, self.text(30003), "files", ".m3u|.m3u8")
        if path and path.lower().endswith((".m3u", ".m3u8")):
            self.take(path)

    def take(self, address):
        """Try a new playlist and keep it if it works. Returns False if the person wants to correct it."""
        busy = xbmcgui.DialogProgress()
        busy.create(self.text(30000), self.text(30011))
        problem = None
        try:
            self.read(address)
        except fetch.FetchError as err:
            problem = err.kind
        finally:
            busy.close()
        if problem:
            log("the new playlist could not be read: " + problem, xbmc.LOGWARNING)
            message = self.text(PROBLEMS[problem])
            if problem != "unreachable":
                xbmcgui.Dialog().ok(self.text(30000), message)
                return False
            # The server may be down for a moment, and nobody wants to type this twice.
            if not xbmcgui.Dialog().yesno(self.text(30000), message + "[CR]" + self.text(30012), nolabel=self.text(30013),
                                          yeslabel=self.text(30014)):
                return False
        self.store.save_address(address)
        self.show_root()
        return True

    def refresh(self):
        address = self.store.address()
        if not address:
            return
        try:
            self.read(address)
        except fetch.FetchError as err:
            log("the playlist could not be read: " + err.kind, xbmc.LOGWARNING)
            self.notify(self.text(PROBLEMS[err.kind]))
            return
        saved = self.store.channels(address)
        self.notify(self.text(30034, saved.total))
        saved.close()
        self.show_root()

    def forget(self):
        if self.store.address() and xbmcgui.Dialog().yesno(
                self.text(30008), self.text(30015), nolabel=self.text(30016), yeslabel=self.text(30017)):
            self.store.forget()
            self.show_root()

    @staticmethod
    def show_root():
        if xbmc.getInfoLabel("Container.FolderPath").startswith(ROOT):
            xbmc.executebuiltin("Container.Update(%s,replace)" % ROOT)

    def run(self, query):
        do = query.get("do", "")
        if do in ("all", "group", "find"):
            self.listing(do, query)
        elif do == "play":
            self.play(query.get("id", ""))
        elif do in ("search", "change", "refresh", "forget"):
            getattr(self, do)()
        elif do in ("phone", "type", "file"):
            getattr(self, "by_" + do)()
        else:
            self.root()


def main(argv):
    try:
        Plugin(int(argv[1])).run(dict(parse_qsl(argv[2].lstrip("?"))))
    except Exception as err:
        # The text of an exception can hold an address, so only its place is logged.
        places = ["%s:%d" % (os.path.basename(frame.filename), frame.lineno) for frame in traceback.extract_tb(sys.exc_info()[2])]
        log("%s at %s" % (type(err).__name__, " ".join(places)), xbmc.LOGERROR)
        if int(argv[1]) >= 0:
            xbmcplugin.endOfDirectory(int(argv[1]), False)

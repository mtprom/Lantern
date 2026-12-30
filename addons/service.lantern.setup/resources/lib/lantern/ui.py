"""The first-run window. Everything it decides lives in controller.py; this file only shows things."""
import glob
import os
import shutil
import tempfile
import threading
import time

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

from .kodiport import ADDON_ID
from .pairing import qr
from .profile import split_url

LIST, MANUAL, SKIP, NEW_CODE, ACTION, LEAVE, BROWSE, QR = 200, 210, 211, 212, 310, 311, 312, 110
LIVE_TV = "plugin://plugin.video.lantern.tv/"
BACK = (xbmcgui.ACTION_PREVIOUS_MENU, xbmcgui.ACTION_NAV_BACK)
PROBLEMS = {"unreachable": 30060, "login": 30061, "notfound": 30062, "tls": 30063, "other": 30064, "address": 30065,
            "write": 30066, "playlist": 30124}


def text(ident, *values):
    out = xbmcaddon.Addon(ADDON_ID).getLocalizedString(ident)
    return out.format(*values) if values else out


def plain(value, limit=80):
    """Text from the network or a file, without the square brackets Kodi reads as formatting."""
    value = "".join(c if c.isprintable() else " " for c in str(value)).replace("[", "(").replace("]", ")")
    return value if len(value) <= limit else value[:limit - 1] + "…"


def explain(err):
    """What a person should read when a profile file could not be used."""
    problems = getattr(err, "problems", None)
    if problems is None:                      # ProfileError: says what is wrong with the file
        return text(30081, err)
    if not problems:
        return text(30081, text(PROBLEMS["write"]))
    kind = problems[0][1]
    names = ", ".join(name for name, other in problems if other == kind)
    if err.retryable:
        return text(30082, ", ".join(name for name, other in problems if other == "unreachable"))
    return text(30083, names, text(PROBLEMS.get(kind, 30064)))


class SetupWindow(xbmcgui.WindowXML):
    def __new__(cls, *args, **kwargs):
        path = xbmcaddon.Addon(ADDON_ID).getAddonInfo("path")
        return super().__new__(cls, "lantern-setup.xml", path, "default", "1080i")

    def __init__(self, name, resume=None, applied=None):
        """resume: (folders being scanned, autoplay) after a restart. applied: (profile, result) applied before the window opened."""
        super().__init__()
        self.name = name
        self.controller = None
        self.chosen = None        # the item to play after the window has closed
        self.browse = ""          # the folder to open after the window has closed
        self.restart = False
        self.skipped = False
        self._resume, self._applied = resume, applied
        self._item = None
        self._live = False        # the button opens Live TV instead of playing
        self._report = None
        self._mode = None
        self._shown = []
        self._touched = False     # the user has moved, so the focus is theirs
        self._armed_at = 0.0
        self._qr_folder = None
        self._lock = threading.RLock()
        self.shown = False

    # Kodi calls

    def onInit(self):
        if self.shown:  # Kodi calls this again when another window closes on top of this one
            return
        self.shown = True
        self.setProperty("title", text(30010, self.name))
        self.setProperty("search_note", text(30021))
        self.setProperty("phone_note", text(30014))
        if self._applied:
            self.controller.applied(*self._applied)
        elif self._resume is not None:
            self.controller.resume(*self._resume)
        else:
            self.show_mode("setup")
            self.setFocusId(MANUAL)
            self.controller.open()

    def onAction(self, action):
        if action.getId() in BACK:
            self._leave()
        elif action.getId() != xbmcgui.ACTION_NONE:
            self._touched = True

    def onClick(self, control):
        if time.monotonic() < self._armed_at:
            return  # the focus moved by itself a moment ago; this press was meant for something else
        self.setProperty("note", "")
        if control == LIST:
            at = self.getControl(LIST).getSelectedPosition()
            with self._lock:
                item = self._shown[at] if 0 <= at < len(self._shown) else None
            if item:
                self.controller.accept(item)
        elif control == MANUAL:
            typed = xbmcgui.Dialog().input(text(30052))
            if typed:
                self.controller.enter(typed)
        elif control == NEW_CODE:
            self.setProperty("locked", "")
            self.setFocusId(LIST if self._shown else MANUAL)
            self.controller.renew_pairing()
        elif control == ACTION:
            if self._mode == "restart":
                self.restart = True
            elif self._live:
                self.browse = LIVE_TV
            else:
                self.chosen = self._item
            self.close()
        elif control == BROWSE:
            self.browse = self._report.url
            self.close()
        elif control in (SKIP, LEAVE):
            self._leave()

    def _leave(self):
        self.skipped = self._mode in ("setup", "busy")
        self.close()

    def finish(self):
        self.controller.close()
        self._drop_qr()

    # Calls from the controller, on any thread

    def show(self, mode, titles=0, item=None, scanning=False, report=None):
        if mode != "setup":
            self.setProperty("note", "")
        with self._lock:
            if mode == "ready":
                self._item = item
                self.setProperty("heading", text(30033))
                self.setProperty("action", text(30034, plain(item["label"], 60)))
                self.setProperty("leave", text(30035))
            elif mode == "live":  # shown like "ready", with other words
                self._live, mode = True, "ready"
                self.setProperty("heading", text(30120))
                self.setProperty("text", text(30121))
                self.setProperty("action", text(30122))
                self.setProperty("leave", text(30035))
            elif mode == "progress":
                self.setProperty("heading", text(30031))
                self.setProperty("leave", text(30035))
            elif mode == "busy":
                self.setProperty("heading", text(30030))
                self.setProperty("text", "")
            elif mode == "empty":
                self.setProperty("heading", text(30033))
                self.setProperty("text", text(30038))
                self._offer_browsing(report)
                self.setProperty("leave", text(30035))
            elif mode == "restart":
                quits = xbmc.getCondVisibility("System.Platform.Android")
                self.setProperty("heading", text(30040))
                self.setProperty("text", text(30041, self.name))
                self.setProperty("action", text(30042 if quits else 30044))
                self.setProperty("leave", text(30043))
            self._mode = mode
            if mode in ("progress", "ready") and not self._live:
                self.progress(titles, mode == "progress" or scanning, report)
            self.show_mode(mode)

    def show_mode(self, mode):
        self._mode = mode
        self.setProperty("mode", mode)
        target = {"setup": LIST if self._shown else MANUAL, "ready": ACTION, "restart": ACTION, "progress": LEAVE,
                  "empty": LEAVE}.get(mode)
        if target:
            self._focus(target)

    def _focus(self, control):
        # A control can only take the focus once its group has been drawn as visible.
        for _ in range(20):
            self.setFocusId(control)
            if self.getFocusId() == control:
                break
            xbmc.sleep(25)
        self._armed_at = time.monotonic() + 0.6

    def progress(self, titles, scanning, report=None):
        """report: controller.Report once the folders have been compared with the library."""
        if self._mode != "ready":
            if scanning or titles:
                self.setProperty("text", text(30032, titles))
            return
        if scanning or not report:
            said = text(30037, titles)
        elif report.files is None:
            said = text(30047, titles)
        elif not report.missing:
            said = text(30036, titles)
        elif report.missing == report.files:
            said = text(30046, report.files) if report.files > 1 else text(30049)
        else:
            said = text(30045, titles, report.missing, report.files)
        self.setProperty("text", said)
        self._offer_browsing(report if report and (report.missing or report.files is None) and not scanning else None)

    def _offer_browsing(self, report):
        self._report = report
        self.setProperty("browse", text(30048) if report and report.url else "")

    def searching(self, active):
        self.setProperty("search_note", text(30023 if self._shown else 30021 if active else 30022))

    def found(self, items):
        rows = []
        for item in items:
            row = xbmcgui.ListItem(plain(item.name))
            row.setLabel2(text(30027, plain(item.server, 40)) + (", " + text(30026) if item.login else ""))
            rows.append(row)
        with self._lock:
            control = self.getControl(LIST)
            at = control.getSelectedPosition()
            current = self._shown[at] if self._touched and 0 <= at < len(self._shown) else None
            first = not self._shown
            self._shown = list(items)
            control.reset()
            control.addItems(rows)
            if current in items:
                control.selectItem(items.index(current))
            self.setProperty("search_note", text(30023))
            if first and not self._touched and self._mode == "setup":
                self._focus(LIST)
            else:
                self._armed_at = max(self._armed_at, time.monotonic() + 0.3)

    def pairing(self, server):
        self._drop_qr()
        if server is None:
            self.setProperty("url", "")
            self.setProperty("phone_note", text(30014))
            return
        # The picture holds the pairing secret: not cached by Kodi, and deleted when the window closes. It gets a folder
        # of its own because Kodi answers "does this file exist" from the last listing of the folder it is in.
        self._qr_folder = tempfile.mkdtemp(prefix="lantern-", dir=xbmcvfs.translatePath("special://temp/"))
        path = os.path.join(self._qr_folder, "code.png")
        with open(path, "wb") as out:
            out.write(qr.png(qr.encode(server.qr_url)))
        self.getControl(QR).setImage(path, False)
        self.setProperty("code", " ".join((server.code[:3], server.code[3:])))
        self.setProperty("locked", "")
        self.setProperty("url", server.url)

    def pairing_locked(self):
        self._drop_qr()
        self.setProperty("url", "")
        self.setProperty("phone_note", text(30015))
        self.setProperty("locked", "1")
        if not self._touched:  # someone on the network can cause this, so do not take the focus from the user
            self._focus(NEW_CODE)

    def _drop_qr(self):
        folder, self._qr_folder = self._qr_folder, None
        if folder:
            shutil.rmtree(folder, ignore_errors=True)

    def problem(self, kind):
        self.setProperty("note", text(PROBLEMS.get(kind, 30064)))

    def ask_login(self, name, url, username):
        """The name comes from the network and anyone there can claim it, so show where the login really goes."""
        dialog = xbmcgui.Dialog()
        server = "%s://%s" % (url.split("://")[0], split_url(url).host)
        warning = text(30095) if url.startswith(("http:", "dav:")) else ""
        if not dialog.yesno(text(30093, plain(name, 40)), text(30094, plain(server, 80), warning),
                            nolabel=text(30097), yeslabel=text(30096)):
            return None
        username = dialog.input(text(30050, plain(name, 40)), defaultt=username)
        if not username:
            return None
        password = dialog.input(text(30051, plain(name, 40)), option=xbmcgui.ALPHANUM_HIDE_INPUT)
        return (username, password)

    def choose(self, name, options):
        at = xbmcgui.Dialog().select(text(30053, plain(name, 40)), [plain(o) for o in options])
        return options[at] if at >= 0 else None

    def play(self, item):
        self.chosen = item
        self.close()


def sweep():
    """Remove pictures left behind if Kodi was killed while the window was open."""
    for folder in glob.glob(os.path.join(glob.escape(xbmcvfs.translatePath("special://temp/")), "lantern-*")):
        shutil.rmtree(folder, ignore_errors=True)


def confirm_untrusted(profile):
    """A profile that another app handed over. Shows where it leads; No is the preselected answer."""
    hosts = profile.hosts
    shown = [plain(h, 60) for h in hosts[:6]]
    if len(hosts) > 6:
        shown.append(text(30076, len(hosts) - 6))
    count = len(profile.sources)
    what = text(30073) if count == 1 else text(30072, count) if count else text(30077)
    if profile.live_tv:
        what = text(30125, what) if count else text(30126)
    message = text(30071, what, "[CR]".join(shown))
    answer = xbmcgui.Dialog().yesno(text(30070), message, nolabel=text(30075), yeslabel=text(30074))
    if not answer and xbmc.Monitor().abortRequested():
        return None
    return answer


def notify(message, heading=""):
    xbmcgui.Dialog().notification(plain(heading) or xbmcaddon.Addon(ADDON_ID).getAddonInfo("name"), plain(message, 120), time=6000)


"""Runs at login: applies waiting profiles, opens the first-run screen, keeps library scans going."""
import os
import threading
import time
import xml.etree.ElementTree as ET

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

from . import apply, profile, ui
from .controller import Controller
from .home import Home
from .inbox import Inbox
from .kodiport import ADDON_ID, KodiPort, log, rpc
from .provision import Provisioner
from .rematch import Rematcher
from .state import State

BAKED = "special://xbmc/system/lantern/profile.json"
OPEN_MESSAGE = "open_setup"
HOME_MESSAGES = ("remove_card", "home_menu", "row_up", "row_down")  # from Home.xml and system/keymaps/lantern.xml
RETRY_SECONDS = 15
HOME = 10000


class Monitor(xbmc.Monitor):
    def __init__(self):
        super().__init__()
        self.open_requested = threading.Event()
        self.home, self.home_request = None, None

    def onNotification(self, sender, method, data):
        if self.home:
            self.home.notice(method)
        if sender == ADDON_ID and method.endswith("." + OPEN_MESSAGE):
            self.open_requested.set()
        elif sender == ADDON_ID and method.rpartition(".")[2] in HOME_MESSAGES:
            self.home_request = method.rpartition(".")[2]


def request_open():
    """Called by default.py, in its own interpreter."""
    rpc("JSONRPC.NotifyAll", sender=ADDON_ID, message=OPEN_MESSAGE, data={})


def search():
    """Also from default.py: ask for words and show the films or series that have them."""
    words = xbmcgui.Dialog().input(ui.text(30109)).strip()
    if not words:
        return
    films, series = KodiPort().find(words)
    names = [(30111, films), (30112, series)]
    found = [(ui.text(label) % total, address) for label, (total, address) in names if total]
    if not found:
        ui.notify(ui.text(30110) % words)
        return
    pick = 0 if len(found) == 1 else xbmcgui.Dialog().contextmenu([label for label, _ in found])
    if pick >= 0:
        KodiPort.browse(found[pick][1])


def app_name():
    return xbmc.getInfoLabel("System.FriendlyName").split(" (")[0].strip() or "Lantern"


def on_android():
    return xbmc.getCondVisibility("System.Platform.Android")


class Service:
    def __init__(self):
        self.monitor = Monitor()
        self.folder = xbmcvfs.translatePath(xbmcaddon.Addon(ADDON_ID).getAddonInfo("profile"))
        self.state = State(os.path.join(self.folder, "state.json"))
        self.port = KodiPort()
        self.provisioner = Provisioner(self.port, self.state, log)
        self.provisioner.on_applied = self._applied
        self.provisioner.agent = xbmc.getUserAgent()
        self.rematcher = Rematcher(self.port, log)
        self.inbox = Inbox(os.path.join(self.folder, "inbox"), self.provisioner, ui.confirm_untrusted, log, self._problem)
        self.home = self.monitor.home = Home(self.port, self.folder)
        self.dashboard = None
        self.window = None
        self._controllers = []    # of closed screens too, while their phone page may still ask for its answer
        self._resume = self.state.resume
        self.waiting = None       # (profile, result) applied while no window was open
        self._baked, self._baked_due = self._read_baked(), 0
        self._stop = threading.Event()
        self._looked = threading.Event()   # the inbox has been looked at once
        # The first-run screen is for people who have no media yet and have not said "Not now".
        self.first_run = self.state.phase == "new" and not self.state.dismissed and not self._has_sources()
        self._skin_changed = time.monotonic()  # the start page has just done it

    # The "Getting ready" page, distro/overlay/addons/skin.estuary/xml/Startup.xml

    def _tell_start_page(self):
        """The page shows itself once. Ask for it at the next start too while there is still a screen to open."""
        if self.first_run or self._resume or self.state.resume:
            # From now on leaving the setup screen passes through the start window without stopping there.
            xbmcgui.Window(HOME).setProperty("lantern_setup", "1")
            self._set_ready(False)
        else:
            self._set_ready(True)

    def _set_ready(self, ready):
        if xbmc.getCondVisibility("Skin.HasSetting(lantern_ready)") != ready:
            xbmc.executebuiltin("Skin.%s(lantern_ready)" % ("SetBool" if ready else "Reset"), True)
            self._skin_changed = time.monotonic()

    def _leave_start_page(self):
        """Nothing to set up after all, for example in a Kodi profile that already has sources."""
        if xbmc.getCondVisibility("Window.IsActive(startup)") and not (self.first_run or self._resume or self.waiting):
            xbmc.executebuiltin("ReplaceWindow(home)")

    # Profiles

    def _read_baked(self):
        if not xbmcvfs.exists(BAKED):
            return None
        source = xbmcvfs.File(BAKED)
        try:
            baked = profile.parse(bytes(source.readBytes(profile.MAX_BYTES + 1)))
        except profile.ProfileError as err:
            log("the built-in profile is not valid: %s" % err, xbmc.LOGERROR)
            return None
        finally:
            source.close()
        return None if self.provisioner.is_applied(baked) else baked

    def _apply_baked(self):
        if self._baked is None:
            return
        if self._baked_due > 0:
            self._baked_due -= 1
            return
        try:
            self.provisioner.provision(self._baked)
            self._baked = None
        except apply.ApplyError as err:
            self._baked_due = RETRY_SECONDS
            log("the built-in profile waits: %s" % err, xbmc.LOGWARNING)
            if not err.retryable:
                self._baked = None

    def _applied(self, wanted, result):
        window = self.window
        if window:
            window.controller.applied(wanted, result)
        elif result.needs_restart or wanted.sources or wanted.live_tv:
            self.waiting = (wanted, result)

    def _problem(self, err):
        window, message = self.window, ui.explain(err)
        if window:
            window.setProperty("note", ui.plain(message, 140))
        else:
            ui.notify(message)

    def _housekeeping(self):
        while not self._stop.is_set() and not self.monitor.abortRequested():
            try:
                self._apply_baked()
                self.inbox.process()
                self._looked.set()
                self.provisioner.tick()
                if not self.dashboard:
                    self.home.tick()
                if self.window is None and not self.dashboard:
                    self.rematcher.tick()
            except Exception as err:
                log("housekeeping: %s: %s" % (type(err).__name__, err), xbmc.LOGERROR)
                self._stop.wait(10)
            self._stop.wait(1)

    # Window

    def open_window(self, resume=None, applied=None):
        """Returns False if Kodi did not show the window, so that the caller tries again."""
        window = self._run_window(resume, applied)
        if self.monitor.abortRequested():
            return True
        if window.shown:
            self._after_window(window, resume)
        return window.shown

    def _run_window(self, resume, applied):
        window = ui.SetupWindow(app_name(), resume, applied)
        window.controller = Controller(window, self.port, self.provisioner, log, app_name())
        self.window = window
        self._controllers = [c for c in self._controllers if c.pairing_open()] + [window.controller]
        watcher = threading.Thread(target=self._close_on_abort, args=(window,), daemon=True)
        watcher.start()
        try:
            window.doModal()
        finally:
            self.window = None
            window.finish()
        return window

    def _after_window(self, window, resume):
        if resume:
            self.state.resume = self.state.autoplay = False
            self.state.follow = []
        if window.skipped and self.state.phase == "new":
            self.state.dismissed = True
        self.state.save()
        if window.restart:
            self._restart()
        elif window.chosen:
            self.port.play(window.chosen)
        elif window.browse:
            self.port.browse(window.browse)

    def _restart(self):
        # Kodi stores skin settings half a second later on a timer thread. Kodi 20 crashed if it ended before that.
        self.monitor.waitForAbort(max(0.01, self._skin_changed + 1 - time.monotonic()))
        # On Android RestartApp only ends the app (nothing in Kodi starts it again), so say what happens: Quit.
        log("restarting so that new logins take effect")
        xbmc.executebuiltin("Quit" if on_android() else "RestartApp")

    def _close_on_abort(self, window):
        opened = time.monotonic()
        while self.window is window:
            # Not shown after a few seconds: Kodi refused it because a dialog came up at the same moment. It gives no
            # error, and doModal() would wait forever, so close and let the main loop try again.
            if self.monitor.abortRequested() or not window.shown and time.monotonic() - opened > 5:
                window.close()
                return
            self._stop.wait(0.2)

    def _has_sources(self):
        """An existing Kodi profile that already has media needs no first-run screen."""
        try:
            root = ET.fromstring(self.port.read_userdata("sources.xml") or b"<sources/>")
            return any(root.findall("%s/source" % kind) for kind in ("video", "music"))
        except ET.ParseError:
            return False

    def _next(self):
        """Do whatever is due. Called a few times a second while nothing else is on the screen."""
        if self.waiting:
            wanted, result = self.waiting
            if result.needs_restart and self.first_run and not on_android():
                # Nobody has touched anything yet, so restart without asking. It happens once: at the next start the
                # logins are read from the file and the profile counts as applied.
                self.waiting = None
                self._restart()
            elif not (result.needs_restart or wanted.autoplay or self.first_run):
                self.waiting = None
                ui.notify(ui.text(30080))
            elif self.open_window(applied=(wanted, result)):
                self.waiting = None
        elif self._resume:
            # The flag stays in the file until the window closes, so the screen comes back after a crash.
            self._resume = not self.open_window(resume=(self.state.follow, self.state.autoplay))
        elif self.dashboard and self._first_screen_due():
            from .streaming import welcome
            welcome()
            self.state.accounts_seen = True
            self.state.save()
            self.first_run = False
            self._leave_start_page()
        elif self.monitor.open_requested.is_set() or self._first_screen_due():
            if self.open_window():
                self.monitor.open_requested.clear()  # a request made while the window was open is answered too
        else:
            return
        if not self.dashboard:
            self.first_run = self.first_run and self.state.phase == "new" and not self.state.dismissed
        self._tell_start_page()

    def _answer_home(self):
        """The Remove button and the long press on the home screen."""
        request, self.monitor.home_request = self.monitor.home_request, None
        condition = xbmc.getCondVisibility
        if not request or not condition("Window.IsActive(home) + !System.HasModalDialog"):
            return
        if self.dashboard and request in ("row_up", "row_down"):
            self.dashboard.tick(-1 if request == "row_up" else 1)
            return
        if request == "home_menu" and not condition("Control.HasFocus(50)"):
            xbmc.executebuiltin("Action(ContextMenu)")
            return
        path = xbmc.getInfoLabel("Container(50).ListItem.Property(path)")
        if request == "home_menu" and xbmcgui.Dialog().contextmenu([ui.text(30130)]) != 0:
            return
        if self.dashboard:
            self.dashboard.hide(xbmc.getInfoLabel("Container(50).ListItem.Property(key)"))
            return
        title = self.home.remove(path)
        if title:
            ui.notify(ui.text(30131), title)

    def _first_screen_due(self):
        # Someone who pressed Back on the start page and is already looking at another window is left alone until they return.
        return (self.first_run and (self.dashboard or self.state.phase == "new") and self._looked.is_set()
                and xbmc.getCondVisibility("Window.IsActive(startup) | Window.IsActive(home)"))

    def run(self):
        # First thing, before other add-ons use the network: Kodi reads passwords.xml on the first network access of
        # the session, so a login written now can work without a restart.
        ui.sweep()
        if xbmc.getCondVisibility("System.AddonIsEnabled(plugin.video.lantern)"):
            from .streaming import Dashboard
            self.dashboard = Dashboard(self.folder)
            self.monitor.home = None
            # 0.1 users may already have completed or skipped the old folder wizard.
            self.first_run = not self.state.accounts_seen

        worker = threading.Thread(target=self._housekeeping, daemon=True)
        try:
            self._tell_start_page()
            self._leave_start_page()
            self._apply_baked()
            worker.start()
            started = False
            while not self.monitor.waitForAbort(0.1 if self.dashboard else 0.25):
                self._answer_home()
                if self.dashboard:
                    self.dashboard.tick()
                else:
                    self.home.steady()
                started = started or xbmc.getCondVisibility("Window.IsVisible(home) | Window.IsActive(startup)")
                # Kodi refuses to open a window over a modal dialog, such as the question about a file from another app.
                if started and not xbmc.getCondVisibility("System.HasModalDialog | Player.HasVideo"):
                    self._next()
        finally:
            self._stop.set()
            for controller in self._controllers:
                controller.shutdown()
            self.provisioner.reassert()
            self._join_threads()

    @staticmethod
    def _join_threads():
        """Kodi waits for every thread of an add-on when it closes, so name any that are slow to finish."""
        deadline = time.monotonic() + 0.7
        others = [t for t in threading.enumerate() if t is not threading.current_thread()]
        for thread in others:
            thread.join(max(0, deadline - time.monotonic()))
        slow = [t.name for t in others if t.is_alive()]
        if slow:
            log("still finishing: " + ", ".join(slow))


def main():
    log("started, Kodi %s" % xbmc.getInfoLabel("System.BuildVersion"))
    Service().run()
    log("stopped")


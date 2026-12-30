"""Apply profiles one at a time, remember them, and have the library filled."""
import threading
import time

from . import apply, livetv

QUIET_SECONDS = 4   # Kodi runs queued scans one after the other, with short gaps
START_SECONDS = 12  # after a restart, until Kodi begins to scan by itself


class Provisioner:
    agent = "Lantern"  # sent when a playlist address is tried

    def __init__(self, port, state, log):
        self.port, self.state, self.log = port, state, log
        self.on_applied = lambda profile, result: None
        self._lock = threading.Lock()
        self._plans = []
        self._music_due = False
        self._busy_until = time.monotonic() + START_SECONDS

    def provision(self, profile):
        """Raises apply.ApplyError. The state is saved before anyone is told that it worked."""
        with self._lock:
            plan = apply.make_plan(profile, self.port)
            undo = lambda: None  # noqa: E731
            if profile.live_tv:
                livetv.check(profile.live_tv, self.agent)
                try:
                    undo = livetv.save(profile.live_tv, self.port)
                except OSError as err:
                    raise apply.ApplyError("nothing was changed: " + type(err).__name__) from None
            try:
                result = apply.apply_plan(plan, self.port)
            except apply.ApplyError:
                undo()
                raise
            if not result.registered:
                self._plans.append(plan)  # Kodi does not know these entries, so it can overwrite them; see reassert()
            self.state.resume = result.needs_restart
            self.state.autoplay = result.needs_restart and profile.autoplay == "first"
            self.state.follow = [url for kind, url in result.folders if kind == "video"] if result.needs_restart else []
            self.state.record(profile.content_hash())
            if not result.needs_restart:  # otherwise Kodi scans everything when it starts, with logins that work
                self._scan(result)
        self.log("applied a profile with %d sources%s; restart needed: %s, sources visible now: %s" % (
            len(profile.sources), " and a Live TV playlist" if profile.live_tv else "", result.needs_restart, result.sources_visible))
        self.on_applied(profile, result)
        return result

    def is_applied(self, profile):
        return profile.content_hash() in self.state.applied

    def _scan(self, result):
        """Nothing is lost if this fails or the power goes: Kodi scans every source at each start (appliance.xml)."""
        self._busy_until = time.monotonic() + QUIET_SECONDS
        try:
            for url, content in result.bound:
                self.port.set_content(url, content, scan=True)
            kinds = {kind for kind, _ in result.folders}
            if "video" in kinds and not result.bound and not self.port.scanning("video"):
                self.port.scan("video")  # known folders, perhaps with a login that works now
            self._music_due = "music" in kinds
        except Exception as err:
            self.log("could not start a scan: %s" % err)

    def scan_again(self):
        if not self.port.scanning("video"):
            self._busy_until = time.monotonic() + QUIET_SECONDS
            self.port.scan("video")

    @property
    def busy_scanning(self):
        now = time.monotonic()
        if self._music_due or self.port.scanning():
            self._busy_until = now + QUIET_SECONDS
        return now < self._busy_until

    def tick(self):
        """Call about once a second. Music has no queued scan, and a second request would stop the first."""
        if self._music_due and not self.port.scanning("music"):
            self._music_due = False
            self.port.scan("music")

    def reassert(self):
        """At shutdown: put back entries that Kodi overwrote from memory while it was running."""
        for plan in self._plans:
            try:
                if apply.reassert(plan, self.port):
                    self.log("restored source entries that Kodi had overwritten")
            except Exception as err:
                self.log("could not check the source files: " + type(err).__name__)

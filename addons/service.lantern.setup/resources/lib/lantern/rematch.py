"""Give titles that were added without internet their real details later."""
import time

BATCH = 20          # Kodi handles these one after the other, and a scan has to wait for them
SECONDS_EACH = 20   # longer than a refresh of one title takes
IDLE_SECONDS = 300  # between looks at the library
OFFLINE_SECONDS = (30, 60, 120, 300)


class Rematcher:
    def __init__(self, port, log):
        self.port, self.log = port, log
        self._due = 0.0
        self._asked, self._give_up_at = set(), 0.0
        self._failed = set()    # asked, but still without a match: not again before the next start
        self._misses = 0

    def tick(self, now=None):
        """Call about once a second."""
        now = time.monotonic() if now is None else now
        if now < self._due or self.port.scanning() or self.port.playing():
            return
        waiting = self.port.waiting_for_match() - self._failed
        if self._asked & waiting and now < self._give_up_at:
            self._due = now + 3
            return
        self._failed |= self._asked & waiting
        waiting -= self._failed
        self._asked = set()
        if not waiting:
            self._due = now + IDLE_SECONDS
        elif not self.port.film_database_answers():
            self._due = now + OFFLINE_SECONDS[min(self._misses, len(OFFLINE_SECONDS) - 1)]
            self._misses += 1
        else:
            self._misses = 0
            self._asked = set(sorted(waiting)[:BATCH])
            self._give_up_at, self._due = now + SECONDS_EACH * len(self._asked), now + 3
            self.log("looking up %d of %d titles that were added without internet" % (len(self._asked), len(waiting)))
            for kind, ident in sorted(self._asked):
                self.port.match_again(kind, ident)

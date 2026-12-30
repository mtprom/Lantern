"""Profiles delivered as files."""
import os
import stat
import time

from . import apply, profile

SETTLE = 10.0          # seconds a damaged file may be, because it is still being copied
MAX_REFUSALS = 3       # after this many refusals, files from other apps are dropped without asking again
RETRY = (3, 5, 10, 20, 30, 60)


def _identity(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


class Inbox:
    """confirm(profile) -> True, False, or None if the question could not be asked (shutting down).

    on_problem(error) gets the ProfileError or ApplyError. A file is only deleted while it is still the one that was read:
    another app can replace it while the question is on the screen or the server is being contacted.
    """

    def __init__(self, folder, provisioner, confirm, log, on_problem=lambda err: None):
        self.folder, self.provisioner, self.confirm = folder, provisioner, confirm
        self.log, self.on_problem = log, on_problem
        self._refusals, self._retries, self._confirmed = 0, {}, set()
        os.makedirs(folder, mode=0o700, exist_ok=True)

    def _read(self, path):
        """Bytes of a regular file. Links are refused, so a link cannot make us read or report another file."""
        handle = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
        with os.fdopen(handle, "rb") as source:
            info = os.fstat(source.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise OSError("not a file")
            return source.read(profile.MAX_BYTES + 1), info

    def process(self):
        """Handle every waiting file once. Returns the number applied."""
        applied = 0
        try:
            names = sorted(n for n in os.listdir(self.folder) if n.lower().endswith(".json") and not n.startswith("."))
        except OSError:
            return 0
        for name in names:
            path = os.path.join(self.folder, name)
            tries, due = self._retries.get(name, (0, 0.0))
            if time.monotonic() < due:
                continue
            try:
                data, info = self._read(path)
            except OSError:
                self._drop(path, name, "cannot be read")
                continue
            try:
                wanted = profile.parse(data)
            except profile.ProfileError as err:
                if time.time() - info.st_mtime > SETTLE or len(data) > profile.MAX_BYTES:
                    self._drop(path, name, str(err), info)
                    self.on_problem(err)
                continue
            digest = wanted.content_hash()
            if name.lower().endswith(".untrusted.json") and digest not in self._confirmed:
                if self._refusals >= MAX_REFUSALS:
                    self._drop(path, name, "refused earlier", info)
                    continue
                answer = self.confirm(wanted)
                if answer is None:
                    return applied
                if not answer:
                    self._refusals += 1
                    self._drop(path, name, "refused on the TV", info)
                    continue
                self._confirmed.add(digest)
            try:
                self.provisioner.provision(wanted)
            except apply.ApplyError as err:
                if err.retryable:
                    self._retries[name] = (tries + 1, time.monotonic() + RETRY[min(tries, len(RETRY) - 1)])
                    if tries == 0:
                        self.log("%s waits: %s" % (name, err))
                        self.on_problem(err)
                else:
                    self._drop(path, name, str(err), info)
                    self.on_problem(err)
                continue
            applied += 1
            self._drop(path, name, None, info)
        return applied

    def _drop(self, path, name, reason, read=None):
        self._retries.pop(name, None)
        try:
            if read is not None and _identity(os.lstat(path)) != _identity(read):
                self.log("inbox file %r was replaced; the new one is next" % name[:80])
                return
            os.unlink(path)
            if reason:
                self.log("deleted inbox file %r: %s" % (name[:80], reason))
        except OSError:
            pass

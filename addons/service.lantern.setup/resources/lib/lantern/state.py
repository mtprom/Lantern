"""The add-on's small state file, and atomic file writing."""
import json
import os
import tempfile

VERSION = 1


def write_atomic(path, data, mode=0o600):
    """Replace a file in one step. A crash leaves either the old or the new content, never half of it."""
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    try:
        mode = os.stat(path).st_mode & 0o777
    except OSError:
        pass
    handle, temp = tempfile.mkstemp(prefix=".lantern-", dir=folder)
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        try:
            os.chmod(temp, mode)
        except OSError:  # Android's shared storage has no permissions to set
            pass
        os.replace(temp, path)
    except BaseException:
        try:
            os.unlink(temp)
        except OSError:
            pass
        raise


class State:
    """phase is "new" or "configured". The other keys are ours: dismissed (the user left the first-run screen),
    resume (show the progress screen after a restart), and for that screen follow (the video folders that were added) and
    autoplay (whether to play the first title)."""

    def __init__(self, path):
        self.path = path
        self.phase = "new"
        self.applied = []
        self.dismissed = False
        self.accounts_seen = False
        self.follow = []
        self.resume = False
        self.autoplay = False
        try:
            with open(path, "rb") as source:
                data = json.loads(source.read(256 * 1024))
            if data.get("version") == VERSION:
                if data.get("phase") in ("new", "configured"):
                    self.phase = data["phase"]
                self.applied = [h for h in data.get("applied", []) if isinstance(h, str)]
                self.accounts_seen = data.get("accounts_seen") is True
                self.dismissed = data.get("dismissed") is True
                self.resume = data.get("resume") is True
                self.autoplay = data.get("autoplay") is True
                self.follow = [url for url in data.get("follow", []) if isinstance(url, str)]
        except (OSError, ValueError, AttributeError, TypeError):
            pass

    def save(self):
        data = {"version": VERSION, "phase": self.phase, "applied": self.applied[-100:],
                "dismissed": self.dismissed, "accounts_seen": self.accounts_seen, "resume": self.resume,
                "autoplay": self.autoplay, "follow": self.follow}
        write_atomic(self.path, json.dumps(data, indent=1).encode())

    def record(self, content_hash):
        self.phase = "configured"
        if content_hash not in self.applied:
            self.applied.append(content_hash)
        self.save()

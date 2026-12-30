import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]


class WaitTimeout(AssertionError):
    pass


def wait_until(check, timeout=15, what="condition", interval=0.1, ignore=()):
    """Return the first truthy result of check(); raise with the last value seen on timeout."""
    deadline = time.monotonic() + timeout
    last = None
    while True:
        try:
            last = check()
            if last:
                return last
        except ignore as error:
            last = error
        if time.monotonic() > deadline:
            raise WaitTimeout(f"timed out after {timeout}s waiting for {what}; last value: {last!r}")
        time.sleep(interval)

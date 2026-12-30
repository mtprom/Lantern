"""Downloads pinned files. Nothing reaches its final path before its hash matches."""

import os
import shutil
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

from .config import LanternError, cache_dir, sha256_file

USER_AGENT = "lantern-build/1"


def open_url(url, attempts=5):
    """GET with a bounded wait when the server says it is busy."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    for attempt in range(attempts):
        try:
            return urllib.request.urlopen(request, timeout=60)
        except urllib.error.HTTPError as exc:
            if (exc.code != 429 and exc.code < 500) or attempt == attempts - 1:
                raise
            after = exc.headers.get("Retry-After", "")
            time.sleep(min(int(after) if after.isdigit() else 5 * 2 ** attempt, 120))
    raise AssertionError("unreachable")


def _download(url, dest, max_size):
    with open_url(url) as response, open(dest, "wb") as out:
        done = 0
        while block := response.read(1 << 20):
            done += len(block)
            if max_size and done > max_size:
                raise LanternError(f"{url}: larger than the pinned {max_size} bytes")
            out.write(block)


def fetch(urls, sha256, dest, size=None, log=print):
    """Get a file from the first URL whose content matches sha256."""
    dest = Path(dest)
    if dest.exists():
        if sha256_file(dest) == sha256:
            return dest
        log(f"cached {dest.name} does not match its pin, fetching again")
    dest.parent.mkdir(parents=True, exist_ok=True)
    errors = []
    for url in urls:
        if not url.startswith("https://"):
            raise LanternError(f"refusing a URL that is not https: {url}")
        handle, tmp = tempfile.mkstemp(dir=dest.parent, prefix=".fetch-")
        os.close(handle)
        try:
            _download(url, tmp, size)
            got = sha256_file(tmp)
            if got != sha256:
                errors.append(f"{url}: SHA-256 {got}, expected {sha256}")
                continue
            os.chmod(tmp, 0o644)
            os.replace(tmp, dest)
            return dest
        except (urllib.error.URLError, OSError, LanternError) as exc:
            errors.append(f"{url}: {exc}")
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
    raise LanternError("download failed:\n  " + "\n  ".join(errors))


def official_apk(cfg, abi, log=print):
    try:
        pin = cfg["official_apks"][abi]
    except KeyError:
        known = ", ".join(cfg["official_apks"])
        raise LanternError(f"no official APK for {abi} (known: {known})") from None
    dest = cache_dir() / "apk" / Path(pin["path"]).name
    local = os.environ.get("LANTERN_APK_DIR")
    if local and not dest.exists():
        # A pre-downloaded copy still has to match the pin below.
        candidate = Path(local) / dest.name
        if candidate.exists():
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(candidate, dest)
    urls = [f"{mirror.rstrip('/')}/{pin['path']}" for mirror in cfg["mirrors"]]
    return fetch(urls, pin["sha256"], dest, pin.get("size"), log)

"""What the TV shows, read the way a person (or their phone camera) would."""
import subprocess
import time

from .util import wait_until

FIELDS = ("mode", "heading", "text", "action", "note", "url", "code", "locked", "search_note")


def setup_screen(kodi):
    """The setup screen's visible texts, all empty when another window is in front."""
    names = [f"Window.Property({f})" for f in FIELDS]
    labels = kodi.rpc("XBMC.GetInfoLabels", labels=names) or {}  # null while Kodi starts
    return {f: labels.get(n, "") for f, n in zip(FIELDS, names)}


REACTION = 1  # seconds between something appearing and a person pressing a key


def react(kodi, *keys):
    time.sleep(REACTION)
    kodi.press(*keys)


def finish_setup(kodi):
    """From "being added" to a video playing, restarting Kodi if the TV asks for it."""
    if wait_mode(kodi, "ready", "restart", timeout=40)["mode"] == "restart":
        react(kodi, "Return")
        wait_until(lambda: setup_screen(kodi)["mode"] != "restart", 20, "Kodi to restart", ignore=(OSError,))
        wait_mode(kodi, "ready", timeout=40)
    react(kodi, "Return")
    kodi.assert_playing()


def wait_mode(kodi, *modes, timeout=30):
    def check():
        shown = setup_screen(kodi)
        return shown if shown["mode"] in modes else None

    return wait_until(check, timeout, f"setup screen mode {' or '.join(modes)}", ignore=(OSError,))


def wait_dialog(kodi, name, timeout=20):
    return wait_until(lambda: kodi.window()["label"] == name, timeout, f"the {name} window",
                      ignore=(OSError,))


def read_qr(kodi, path):
    """Photograph the screen and decode the QR code in it."""
    kodi.screenshot(path)
    found = subprocess.run(["zbarimg", "-q", "--raw", str(path)], capture_output=True, text=True, timeout=20)
    return found.stdout.strip()


def play_from_home(kodi):
    """Play the newest movie from the home screen with the remote: down into the row, OK."""
    wait_until(lambda: kodi.window()["label"] == "Home", 10, "the home screen")
    wait_until(lambda: kodi.label("Container(51).NumItems") not in ("", "0"), 10, "the row of movies")
    react(kodi, "Down", "Return")

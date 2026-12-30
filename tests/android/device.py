"""Thin helpers over adb plus the assertions shared by the Android tests. Stdlib only."""
import json
import re
import socket
import subprocess
import time

HOME_WINDOW = 10000
FULLSCREEN_VIDEO_WINDOW = 12005


class Device:
    def __init__(self, serial, package, rpc_port=19090):
        self.serial, self.package, self.rpc_port = serial, package, rpc_port

    # adb -----------------------------------------------------------------
    def adb(self, *args, timeout=120, binary=False):
        r = subprocess.run(["adb", "-s", self.serial, *args], capture_output=True, timeout=timeout)
        return r.stdout if binary else r.stdout.decode("utf-8", "replace") + (
            r.stderr.decode("utf-8", "replace") if r.returncode else "")

    def shell(self, command, timeout=120):
        return self.adb("shell", command, timeout=timeout)

    def key(self, code):
        self.shell(f"input keyevent KEYCODE_{code}")

    def screenshot(self, path):
        data = self.adb("exec-out", "screencap", "-p", binary=True)
        start = data.find(b"\x89PNG")
        if start < 0:
            return False
        with open(path, "wb") as f:
            f.write(data[start:])
        return True

    def ui_xml(self):
        """Current accessibility tree, or '' when uiautomator cannot get one."""
        try:
            out = self.shell("rm -f /data/local/tmp/ui.xml; "
                             "uiautomator dump /data/local/tmp/ui.xml >/dev/null 2>&1; "
                             "cat /data/local/tmp/ui.xml", timeout=90)
        except subprocess.TimeoutExpired:
            return ""
        i = out.find("<?xml")
        return out[i:] if i >= 0 else ""

    def focus(self):
        """(package, activity) of the focused window."""
        out = self.shell("dumpsys window displays | grep -E 'mCurrentFocus|mFocusedApp'")
        for name in ("mCurrentFocus", "mFocusedApp"):
            m = re.search(name + r"=\S*\{[^}]*?\s([\w.]+)/([\w.$]+)", out)
            if m:
                return m.group(1), m.group(2)
        return None, None

    def pid(self):
        return self.shell(f"pidof {self.package}").strip()

    # Kodi ----------------------------------------------------------------
    @property
    def files(self):
        return f"/sdcard/Android/data/{self.package}/files"

    def kodi_log(self):
        """The whole kodi.log (its name follows the app name), '' if absent."""
        return self.shell(f"cat {self.files}/.*/temp/*.log 2>/dev/null")

    def rpc(self, method, timeout=30, **params):
        """JSON-RPC over TCP 9090. Kodi listens there on loopback by default, so an
        adb forward reaches it without enabling the web server."""
        self.adb("forward", f"tcp:{self.rpc_port}", "tcp:9090")
        req = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        with socket.create_connection(("127.0.0.1", self.rpc_port), timeout=timeout) as s:
            s.sendall(json.dumps(req).encode())
            buf, end = "", time.time() + timeout
            dec = json.JSONDecoder()
            while time.time() < end:
                chunk = s.recv(65536)
                if not chunk:
                    raise ConnectionError("JSON-RPC closed the connection (Kodi not listening yet?)")
                buf += chunk.decode("utf-8", "replace")
                while buf.strip():
                    try:
                        obj, n = dec.raw_decode(buf.lstrip())
                    except ValueError:
                        break
                    buf = buf.lstrip()[n:]
                    if obj.get("id") == 1:       # skip notifications
                        if "error" in obj:
                            raise RuntimeError(obj["error"])
                        return obj["result"]
        raise TimeoutError(method)

    def try_rpc(self, method, **params):
        try:
            return self.rpc(method, **params)
        except (OSError, RuntimeError):
            return None

    # assertions ----------------------------------------------------------
    def kodi_window(self):
        """{'id','label'} of the active Kodi window, None if Kodi is not answering."""
        r = self.try_rpc("GUI.GetProperties", properties=["currentwindow"])
        return r and r["currentwindow"]

    def home_reached(self):
        """(True, how) when Kodi's home window is active. JSON-RPC decides when it
        answers; before that, Home.xml loaded by the running process counts. logcat is
        filtered by pid because kodi.log may still be the previous run's."""
        w = self.kodi_window()
        if w:
            return w["id"] == HOME_WINDOW, f"jsonrpc window {w['id']} {w['label']}"
        pid = self.pid()
        hit = pid and re.search(r"Loading skin file: Home\.xml.*",
                                self.shell(f"logcat -d --pid={pid.split()[0]}"))
        return bool(hit), "logcat " + hit.group(0) if hit else "no evidence"

    def playback_state(self):
        players = self.try_rpc("Player.GetActivePlayers")
        if not players:
            return None
        p = self.try_rpc("Player.GetProperties", playerid=players[0]["playerid"],
                         properties=["time", "totaltime", "speed", "percentage"])
        if not p:
            return None
        t = p["time"]
        p["seconds"] = t["hours"] * 3600 + t["minutes"] * 60 + t["seconds"] + t["milliseconds"] / 1000
        return p

    def wait(self, predicate, timeout, interval=3):
        end = time.time() + timeout
        while time.time() < end:
            v = predicate()
            if v:
                return v
            time.sleep(interval)
        return None

    def assert_home_reached(self, timeout=120):
        last = [None]

        def check():
            last[0] = self.home_reached()
            return last[0][0]
        assert self.wait(check, timeout), f"home screen not reached: {last[0]}"
        return last[0][1]

    def assert_playback_started(self, timeout=120, advance=1.0):
        """The player clock must advance, not just a player exist."""
        first = self.wait(self.playback_state, timeout)
        assert first, "no active player"
        moved = self.wait(lambda: (lambda s: s and s["seconds"] >= first["seconds"] + advance and s)
                          (self.playback_state()), timeout)
        assert moved, f"player clock stuck at {first['seconds']}s"
        return first["seconds"], moved["seconds"]

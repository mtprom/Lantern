"""Runs an isolated Kodi: private HOME, private asset root, private X display and private network address."""
import json
import os
import random
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
import urllib.request
import warnings
import xml.etree.ElementTree as ET
from functools import partial
from pathlib import Path

from .util import REPO, wait_until

sys.path.insert(0, str(REPO / "tools"))
from lanternlib import config, scrapers  # noqa: E402

# Kodi 22 with our patches, from a build folder. It has no start script, so ours is used.
BINARY = os.environ.get("LANTERN_KODI_BINARY", "")
SYSTEM_ROOT = Path(os.environ.get("LANTERN_KODI_ROOT") or Path(BINARY).parent)
KODI = str(Path(__file__).with_name("start.sh"))
APP = "lantern"  # names the data folder and the log
# Folders of the asset root. A build folder holds much more.
ASSETS = ("addons", "media", "system", "userdata")
ADDON = "service.lantern.setup"
ADDON_DATA = Path("userdata/addon_data") / ADDON
PORT = 8080
# Test traffic must not go through a proxy configured in the environment.
_DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}))

ADVANCED_SETTINGS = """<advancedsettings version="1.0">
  <loglevel hide="false">{loglevel}</loglevel>
  <setting id="services.webserver">true</setting>
  <setting id="services.webserverport">{port}</setting>
  <setting id="services.webserverauthentication">false</setting>
  <setting id="services.webserverssl">false</setting>
  <setting id="services.esenabled">false</setting>
</advancedsettings>
"""


class RpcError(Exception):
    pass


class EarlyExit(AssertionError):
    pass


def build_asset_root(target, with_addon=True, baked_profile=None):
    """Copy Kodi's asset root the way the distribution lays it out.

    Files are symlinks into the build folder, except those the distribution replaces, so nothing is
    written there. Every add-on in addons/ is copied and listed in system/addon-manifest.xml, which is
    what makes Kodi enable it without asking.
    """
    target = Path(target)
    for folder in ASSETS:
        shutil.copytree(SYSTEM_ROOT / folder, target / folder, copy_function=os.symlink)
    if with_addon:
        overlay = REPO / "distro" / "overlay"
        if overlay.is_dir():
            for source in overlay.rglob("*"):
                if source.is_file():
                    _replace(target / source.relative_to(overlay),
                             source.read_bytes().replace(b"@APP_NAME@", b"Lantern"))
        for source in sorted(p.parent for p in (REPO / "addons").glob("*/addon.xml")):
            destination = target / "addons" / source.name
            if not destination.exists():
                shutil.copytree(source, destination, ignore=shutil.ignore_patterns("__pycache__", "tests"))
            _add_to_manifest(target, source.name)
        names = [p.relative_to(SYSTEM_ROOT).as_posix() for p in (SYSTEM_ROOT / "addons").glob("metadata.*/**/*") if p.is_file()]
        ours = scrapers.build(config.load(), lambda name: (SYSTEM_ROOT / name).read_bytes(), names)
        for name, data in ours.items():
            _replace(target / name, data)
        for name in scrapers.ids(ours):
            _add_to_manifest(target, name)
    if baked_profile is not None:
        _replace(target / "system" / "lantern" / "profile.json", json.dumps(baked_profile).encode())
    return target


def _add_to_manifest(root, addon):
    manifest = root / "system" / "addon-manifest.xml"
    tree = ET.parse(manifest)
    if addon not in [e.text for e in tree.getroot()]:
        ET.SubElement(tree.getroot(), "addon").text = addon
        _replace(manifest, ET.tostring(tree.getroot(), encoding="utf-8", xml_declaration=True))


def _replace(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)  # never write through a symlink
    path.write_bytes(data)


class Kodi:
    def __init__(self, workdir, asset_root, lan=None, last=50, debug_log=True):
        """Without a lan Kodi runs in the caller's network namespace."""
        self.work = Path(workdir)
        self.work.mkdir(parents=True, exist_ok=True)
        self.root = Path(asset_root)
        self.home = self.work / "home"
        self.data = self.home / f".{APP}"
        self.addon_data = self.data / ADDON_DATA
        self.inbox = self.addon_data / "inbox"
        self.log_path = self.data / "temp" / f"{APP}.log"
        self.lan, self.last, self.host = lan, last, lan.address(last) if lan else "127.0.0.1"
        self.presses = []
        self.environment = {}  # more variables for Kodi
        self._starts = 0  # by start()
        self.process = None
        self.started_at = None
        self.display = None
        self._xvfb = None
        self._out = None
        userdata = self.data / "userdata"
        userdata.mkdir(parents=True)
        (userdata / "advancedsettings.xml").write_text(
            ADVANCED_SETTINGS.format(port=PORT, loglevel=1 if debug_log else 0))

    # Process control

    def start(self, wait=True, retry=True):
        assert self.process is None, "already running"
        self._start_display()
        env = {k: v for k, v in os.environ.items()
               if not k.lower().endswith("_proxy") and not k.startswith("PYTHON")}
        env.update(HOME=str(self.home), KODI_HOME=str(self.root), DISPLAY=self.display,
                   LIBGL_ALWAYS_SOFTWARE="1", LP_NUM_THREADS="1", XDG_RUNTIME_DIR=str(self.work),
                   PULSE_SERVER="unix:/nonexistent", DBUS_SESSION_BUS_ADDRESS="disabled:",
                   TZ="UTC", LANG="C.UTF-8", **self.environment)
        self._out = open(self.work / "kodi.stdout", "a")
        self.started_at = time.monotonic()
        command = [KODI, "--windowing=x11"]
        start = partial(self.lan.popen, self.last) if self.lan else subprocess.Popen
        self.process = start(
            command, env=env, cwd=self.work, stdin=subprocess.DEVNULL,
            stdout=self._out, stderr=self._out, start_new_session=True)
        self._starts += 1
        if wait:
            try:
                self.wait_ready()
            except EarlyExit:
                # Kodi 20.5 sometimes crashed while starting, in libudev (see docs/TESTING.md). A crash before the
                # add-on's first line says nothing about it, so try once more, visibly.
                if not retry or f"[{ADDON}] started" in self.all_logs():
                    raise
                self._forget_process()
                warnings.warn(f"retried a start: {self.crash_report()}")
                return self.start(retry=False)
        return self

    @property
    def restarts(self):
        """How often Kodi restarted by itself. Only the last two logs exist, so this counts up to one."""
        return len(re.findall(r"Starting .*Platform:", self.all_logs())) - self._starts

    def wait_ready(self, timeout=40):
        def ready():
            if self.process.poll() is not None:
                raise EarlyExit(f"Kodi exited early; see {self.work}/kodi.stdout")
            return self.rpc("JSONRPC.Ping") == "pong" and self.window()["id"] != 0

        wait_until(ready, timeout, "Kodi JSON-RPC", ignore=(OSError, RpcError))
        return time.monotonic() - self.started_at

    def quit(self, timeout=20):
        """Ask Kodi to exit; return (seconds, exit code)."""
        begin = time.monotonic()
        try:
            self.rpc("Application.Quit")
        except OSError:  # the web server may go away before it answers
            pass
        try:
            code = self.process.wait(timeout)
        except subprocess.TimeoutExpired:
            # Kodi's own deadlock, see "Known hangs" in docs/TESTING.md. Its settings are saved by then. Every other
            # hang still fails, and this one is reported.
            if not self._weather_deadlock():
                raise
            warnings.warn("Kodi hung while quitting: CancelJobs waits for the weather job, which waits for it")
            self.kill()
            return time.monotonic() - begin, None
        self._forget_process()
        return time.monotonic() - begin, code

    def _weather_deadlock(self):
        """Is the running Kodi stuck between CJobManager::CancelJobs and CWeatherManager::OnJobComplete?"""
        if not shutil.which("gdb"):
            return False
        listing = subprocess.run(["ps", "-o", "pid=,comm=", "-g", str(self.process.pid)], capture_output=True, text=True)
        pids = [line.split()[0] for line in listing.stdout.splitlines() if Path(BINARY).name[:15] in line]
        if len(pids) != 1:
            return False
        stacks = subprocess.run(["gdb", "-p", pids[0], "-batch", "-ex", "thread apply all bt 12"], timeout=60,
                                capture_output=True, text=True, stdin=subprocess.DEVNULL).stdout
        (self.work / "hang.log").write_text(stacks)
        threads = stacks.split("\nThread ")
        return (any("CJobManager::CancelJobs" in t for t in threads)
                and any("CApplicationMessenger::SendMsg" in t and "CWeatherManager::OnJobComplete" in t for t in threads))

    def kill(self):
        """End Kodi at once, like a power cut."""
        try:
            os.killpg(self.process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        self.process.wait(10)
        self._forget_process()

    def crash_report(self):
        """Stack of the crashed thread if Kodi dumped core, else None. Forgets the crash."""
        # The start script writes a report and deletes the core; if it was killed first, the core is still there.
        for report in self.home.glob("kodi_crashlog-*.log"):
            thread = re.search(r"^Thread 1 .*\n((?:#.*\n)+)", report.read_text(errors="replace"), re.M)
            report.replace(self.work / "crash.log")
            if thread:
                return "Kodi crashed\n" + "\n".join(line[:160] for line in thread.group(1).splitlines()[:15])
        cores = list(self.work.glob("core*"))
        if not cores:
            return None
        stack = "Kodi crashed"
        if shutil.which("gdb"):
            result = subprocess.run(["gdb", "-batch", "-ex", "bt 15", BINARY, str(cores[0])], timeout=60,
                                    capture_output=True, text=True, stdin=subprocess.DEVNULL)
            stack += "\n" + "\n".join(re.findall(r"^#\d.*", result.stdout, re.M))
        for core in cores:
            core.unlink()  # hundreds of megabytes each
        return stack

    def close(self):
        if self.process is not None:
            self.kill()
        if self._xvfb is not None:
            self._xvfb.terminate()
            self._xvfb.wait(10)
            self._xvfb = None

    def _forget_process(self):
        self.process = None
        self._out.close()

    def _start_display(self):
        if self._xvfb is not None:
            return
        # A fixed number makes Xvfb take a lock file. Letting it choose (-displayfd) does not, and then two
        # servers in different network namespaces can end up behind the same socket path.
        for _ in range(20):
            number = random.randrange(100, 30000)
            self._xvfb = subprocess.Popen(
                ["Xvfb", f":{number}", "-screen", "0", "1280x720x24", "+extension", "GLX", "-nolisten", "tcp"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            socket = Path(f"/tmp/.X11-unix/X{number}")
            wait_until(lambda: socket.exists() or self._xvfb.poll() is not None, 10, "Xvfb")
            if self._xvfb.poll() is None:
                self.display = f":{number}"
                return
        raise RuntimeError("Xvfb did not start")

    # Remote control

    def rpc(self, method, **params):
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
        request = urllib.request.Request(f"http://{self.host}:{PORT}/jsonrpc", body,
                                         {"Content-Type": "application/json"})
        with _DIRECT.open(request, timeout=10) as response:
            answer = json.load(response)
        if "error" in answer:
            raise RpcError(f"{method}: {answer['error']}")
        return answer["result"]

    def press(self, *keys, settle=0.4):
        """Send real X key events, one at a time, as a remote would. Every press is counted."""
        env = dict(os.environ, DISPLAY=self.display)
        for key in keys:
            subprocess.run(["xdotool", "key", key], env=env, check=True, timeout=10)
            self.presses.append(key)
            time.sleep(settle)

    def window(self):
        return self.rpc("GUI.GetProperties", properties=["currentwindow"])["currentwindow"]

    def label(self, name):
        return self.rpc("XBMC.GetInfoLabels", labels=[name])[name]

    def condition(self, name):
        return self.rpc("XBMC.GetInfoBooleans", booleans=[name])[name]

    def screenshot(self, path):
        subprocess.run(["import", "-window", "root", "-display", self.display, str(path)],
                       check=True, timeout=20, capture_output=True)

    # State

    def log(self):
        return self.log_path.read_text(errors="replace") if self.log_path.exists() else ""

    def all_logs(self):
        """Current and previous log, and everything written to stdout."""
        old = self.log_path.with_name(f"{APP}.old.log")
        extra = [old, self.work / "kodi.stdout"]
        return self.log() + "".join(p.read_text(errors="replace") for p in extra if p.exists())

    def python_errors(self):
        return re.findall(r"^.*(?:EXCEPTION Thrown|Traceback \(most recent).*(?:\n(?!\d{4}-).*)*",
                          self.log(), re.M)

    def sources(self, media="video"):
        """Named sources in sources.xml as {name: url}."""
        path = self.data / "userdata" / "sources.xml"
        if not path.exists():
            return {}
        return {s.findtext("name"): s.findtext("path")
                for s in ET.parse(path).getroot().iterfind(f"{media}/source")}

    def passwords_xml(self):
        path = self.data / "userdata" / "passwords.xml"
        return path.read_text() if path.exists() else ""

    def video_paths(self):
        """Paths with a content type in the video database as {path: (content, scraper)}."""
        databases = sorted((self.data / "userdata" / "Database").glob("MyVideos*.db"))
        if not databases:
            return {}
        with sqlite3.connect(f"file:{databases[-1]}?mode=ro", uri=True, timeout=5) as db:
            rows = db.execute("select strPath, strContent, strScraper from path "
                              "where strContent is not null and strContent != ''").fetchall()
        db.close()
        return {path: (content, scraper) for path, content, scraper in rows}

    def movies(self):
        return self.rpc("VideoLibrary.GetMovies", properties=["file", "year"]).get("movies", [])

    def episodes(self):
        return self.rpc("VideoLibrary.GetEpisodes", properties=["file"]).get("episodes", [])

    def state(self):
        path = self.addon_data / "state.json"
        return json.loads(path.read_text()) if path.exists() else None

    def drop_in_inbox(self, profile, name="profile.json"):
        """Place a profile in the inbox atomically, as adb push followed by a rename would."""
        self.inbox.mkdir(parents=True, exist_ok=True)
        data = profile if isinstance(profile, bytes) else json.dumps(profile).encode()
        unfinished = self.inbox / (name + ".part")
        unfinished.write_bytes(data)
        unfinished.rename(self.inbox / name)

    def playback_seconds(self):
        players = self.rpc("Player.GetActivePlayers")
        if not players:
            return None
        t = self.rpc("Player.GetProperties", playerid=players[0]["playerid"],
                     properties=["time"])["time"]
        return t["hours"] * 3600 + t["minutes"] * 60 + t["seconds"] + t["milliseconds"] / 1000

    def assert_playing(self, timeout=20, advance=2):
        """Playback runs and its clock moves forward by at least `advance` seconds."""
        first = wait_until(self.playback_seconds, timeout, "playback to start")
        wait_until(lambda: (self.playback_seconds() or 0) >= first + advance, timeout,
                   f"playback time to pass {first + advance:.1f}s")

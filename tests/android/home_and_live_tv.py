#!/usr/bin/env python3
"""home_and_live_tv.py --out DIR    After pair_and_play.py: the home screen with remote keys, then Live TV from a test provider.

Needs a build with LANTERN_TEST_JSONRPC=1.
"""
import argparse
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "integration"))
from device import Device  # noqa: E402
from test_live_tv import ROOT, SECONDS, STREAM_KEY, TOKEN, Provider  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--serial", default="emulator-5580")
    ap.add_argument("--package", default="app.lantern.tv")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--only-live-tv", action="store_true")
    args = ap.parse_args()
    device = Device(args.serial, args.package)

    def label(name):
        return (device.try_rpc("XBMC.GetInfoLabels", labels=[name]) or {}).get(name, "")

    def picture(name):
        device.screenshot(str(args.out / f"{name}.png"))

    def wait_label(name, wanted, timeout=60):
        assert device.wait(lambda: label(name) == wanted, timeout, 1), f"{name} is {label(name)!r}, not {wanted!r}"

    if not args.only_live_tv:
        home(device, label, wait_label, picture)
    live_tv(device, args, label, picture)


def home(device, label, wait_label, picture):
    for player in device.rpc("Player.GetActivePlayers"):
        device.rpc("Player.Stop", playerid=player["playerid"])
    device.rpc("GUI.ActivateWindow", window="home")
    films = device.rpc("VideoLibrary.GetMovies")["movies"]
    for hour, film in enumerate(films[:2]):
        device.rpc("VideoLibrary.SetMovieDetails", movieid=film["movieid"], lastplayed=f"2030-01-01 2{hour}:00:00",
                   resume={"position": 600, "total": 5400})
    second, first = films[0]["label"], films[1]["label"]
    wait_label("Skin.String(cw.1.title)", first, 120)
    wait_label("System.CurrentControlID", "11")
    picture("home")
    device.key("DPAD_RIGHT")
    wait_label("System.CurrentControlID", "12")
    began = time.monotonic()
    device.key("DPAD_CENTER")
    wait_label("Skin.String(cw.1.title)", second)
    print("removed after %.1f s" % (time.monotonic() - began))
    for key, control in (("DPAD_DOWN", "50"), ("DPAD_DOWN", "51"), ("DPAD_UP", "50")):
        device.key(key)
        wait_label("System.CurrentControlID", control)
    device.shell("input keyevent --longpress KEYCODE_DPAD_CENTER")
    device.wait(lambda: (device.kodi_window() or {}).get("label") == "Context menu", 20, 1)
    picture("long-press")
    assert device.kodi_window()["label"] == "Context menu", device.kodi_window()
    device.key("DPAD_CENTER")
    device.wait(lambda: not label("Skin.String(cw.1.title)"), 30, 1)
    assert label("Skin.String(cw.1.title)") == "" and len(device.rpc("VideoLibrary.GetMovies")["movies"]) == len(films)
    picture("home-after")


def live_tv(device, args, label, picture):
    with tempfile.TemporaryDirectory() as folder:
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=25:duration=60",
                        "-f", "lavfi", "-i", "sine=frequency=440:duration=60", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                        "-g", str(25 * SECONDS), "-sc_threshold", "0", "-c:a", "aac", "-f", "segment", "-segment_time", str(SECONDS),
                        "-segment_format", "mpegts", f"{folder}/%03d.ts"], check=True)
        provider = Provider("0.0.0.0", Path(folder))
        port = provider.base.rsplit(":", 1)[1]
        provider.base = f"http://10.0.2.2:{port}"  # the host, seen from the guest
        try:
            profile = Path(folder) / "tv.json"
            profile.write_text(json.dumps({"version": 1, "sources": [], "live_tv": provider.url.replace("0.0.0.0", "10.0.2.2")}))
            subprocess.run(["adb", "-s", args.serial, "shell", f"content write --uri content://{args.package}.setup/profile"],
                           stdin=profile.open(), check=True)
            assert device.wait(lambda: any(TOKEN in path for path in provider.requests), 90, 1), "the playlist was not asked for"
            time.sleep(5)
            device.rpc("GUI.ActivateWindow", window="videos", parameters=[ROOT, "return"])
            assert device.wait(lambda: int(label("Container.NumItems") or 0) > 3, 90, 1), "no list"
            picture("live-tv")
            groups = device.rpc("Files.GetDirectory", directory=ROOT, media="video")["files"]
            news = next(g for g in groups if g["label"].startswith("News"))
            channel = device.rpc("Files.GetDirectory", directory=news["file"], media="video")["files"][0]
            device.rpc("Player.Open", item={"file": channel["file"]})
            device.assert_playback_started(120)
            picture("live-tv-playing")
        finally:
            provider.stop()
    log = device.kodi_log()
    print(json.dumps({"channel": channel["label"], "playlist address in log": TOKEN in log, "stream address in log": STREAM_KEY in log}))


if __name__ == "__main__":
    main()

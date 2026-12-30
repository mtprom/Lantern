#!/usr/bin/env python3
"""Check that playback really runs in a Kodi-based app that is already on its home screen.

    playback.py --package PKG --out DIR [--media FILE | --url URL]

--media is pushed to the device; without either, ffmpeg makes a test clip. Playback is started
with JSON-RPC Player.Open, so this tests the player, not the navigation leading to it.
Exit 0 when the player clock advanced.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from device import Device  # noqa: E402


def make_clip(path, codec, seconds, size):
    venc = {"h264": ["libx264", "-preset", "veryfast", "-profile:v", "baseline"],
            "mpeg4": ["mpeg4", "-q:v", "6"], "mpeg2": ["mpeg2video", "-q:v", "6"]}[codec]
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error",
                    "-f", "lavfi", "-i", f"testsrc=size={size}:rate=12:duration={seconds}",
                    "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
                    "-c:v", *venc, "-pix_fmt", "yuv420p", "-g", "12", "-c:a", "aac", "-b:a", "64k", path],
                   check=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--serial", default=os.environ.get("SERIAL", "emulator-5580"))
    ap.add_argument("--package", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--media")
    ap.add_argument("--url")
    ap.add_argument("--codec", default="h264", choices=("h264", "mpeg4", "mpeg2"))
    ap.add_argument("--size", default="320x180")
    ap.add_argument("--seconds", type=int, default=120)
    ap.add_argument("--timeout", type=float, default=180)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    d = Device(a.serial, a.package)
    target = a.url
    if not target:
        clip = a.media or os.path.join(a.out, f"clip-{a.codec}.mkv")
        if not a.media:
            make_clip(clip, a.codec, a.seconds, a.size)
        # The app's own external directory is readable without any storage permission.
        target = f"{d.files}/{os.path.basename(clip)}"
        d.adb("push", clip, target, timeout=600)
    t0 = time.time()
    d.try_rpc("Player.Open", item={"file": target})
    result = {"target": os.path.basename(target)}
    try:
        first, moved = d.assert_playback_started(a.timeout)
        result.update(ok=True, clock=[first, moved], wall=round(time.time() - t0, 1))
        s1, w1 = d.playback_state()["seconds"], time.time()
        time.sleep(20)
        s2 = d.playback_state()
        if s2:
            result["clock_rate"] = round((s2["seconds"] - s1) / (time.time() - w1), 2)
    except AssertionError as e:
        result.update(ok=False, error=str(e))
    d.screenshot(os.path.join(a.out, "playback.png"))
    log = d.kodi_log()
    with open(os.path.join(a.out, "playback-kodi.log"), "w") as f:
        f.write(log)
    tail = log[log.rfind("VideoPlayer::OpenFile"):]
    result["evidence"] = [ln.strip()[-220:] for ln in tail.splitlines() if re.search(
        r"OpenFile|Creating (Demuxer|video|audio)|Opening stream|MediaCodec|Using codec|AudioTrack|error <", ln)][:25]
    labels = d.try_rpc("XBMC.GetInfoLabels", labels=[
        "VideoPlayer.VideoCodec", "VideoPlayer.VideoResolution", "Player.Process(VideoDecoder)",
        "Player.Process(VideoHwDecoder)", "Player.Process(AudioDecoder)"])
    result["labels"] = labels
    d.try_rpc("Player.Stop", playerid=1)
    with open(os.path.join(a.out, "playback.json"), "w") as f:
        json.dump(result, f, indent=1)
    print(json.dumps(result, indent=1))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())

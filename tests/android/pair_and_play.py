#!/usr/bin/env python3
"""Pair a phone with the setup screen on an emulator, add a share, and play the first title.

Reads the QR code off the screen, drives the add-on's own page in headless Chromium, then presses OK on the TV until
video plays. Every remote press is counted. The media server is this host, seen by the emulator as 10.0.2.2.
"""
import argparse
import json
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "integration")]
from device import Device  # noqa: E402
from harness import media, phone  # noqa: E402
from harness.webserver import MediaWebServer  # noqa: E402


RELAY = 28471


def scan_code(device, out):
    picture = out / "setup.png"
    device.screenshot(str(picture))
    found = subprocess.run(["zbarimg", "-q", "--raw", str(picture)], capture_output=True, text=True).stdout.strip()
    return found or None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--serial", default="emulator-5580")
    ap.add_argument("--package", default="app.lantern.tv")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--dav", action="store_true", help="WebDAV with a login instead of an open HTTP folder")
    ap.add_argument("--timeout", type=int, default=300)
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    device = Device(args.serial, args.package)
    login = ("viewer", "s3cret-Pass") if args.dav else ("", "")
    server = MediaWebServer(media.library(), host="0.0.0.0", dav=args.dav, username=login[0] or None,
                            password=login[1] or None)
    started, presses, relay = time.monotonic(), 0, None
    try:
        link = device.wait(lambda: scan_code(device, args.out), args.timeout)
        target = urlsplit(link)
        # The page listens on the TV's LAN address only, and adb forward ends at the TV's loopback, so relay inside.
        relay = subprocess.Popen(["adb", "-s", args.serial, "shell",
                                  f"nc -s 127.0.0.1 -p {RELAY} -L nc {target.hostname} {target.port}"])
        device.adb("forward", f"tcp:{target.port}", f"tcp:{RELAY}")
        assert device.wait(lambda: f"127.0.0.1:{RELAY}" in device.shell("netstat -ltn"), 60), "relay did not start"
        with phone.open_page(link, [f"--host-resolver-rules=MAP {target.hostname} 127.0.0.1"]) as page:
            page.set_default_timeout(90000)
            address = f"{'dav' if args.dav else 'http'}://10.0.2.2:{server.port}/movies/"
            phone.fill_source(page, address, *login)
            page.screenshot(path=str(args.out / "phone.png"))
            phone.send(page)
            seen, last = [], time.monotonic()
            while time.monotonic() - started < args.timeout:
                try:
                    text = phone.status(page)
                except Exception:  # the page may change while it is read
                    text = ""
                if text and (not seen or seen[-1] != text):
                    seen.append(text)
                    print("phone:", text)
                if device.playback_state():
                    break
                if time.monotonic() - last > 25:
                    last = time.monotonic()
                    presses += 1
                    device.screenshot(str(args.out / f"before-press-{presses}.png"))
                    device.key("DPAD_CENTER")
        device.assert_playback_started(args.timeout)
        device.screenshot(str(args.out / "playing.png"))
        # Playback may start before the scan has finished; the library must fill all the same.
        want = len(media.MOVIES)
        device.wait(lambda: (device.try_rpc("VideoLibrary.GetMovies") or {"limits": {"total": 0}})["limits"]["total"]
                    >= want, args.timeout, 10)
        titles = device.rpc("VideoLibrary.GetMovies")
        assert titles["limits"]["total"] == want, titles
        report = {"presses": presses, "seconds": round(time.monotonic() - started, 1), "phone": seen, "titles": titles}
        (args.out / "report.json").write_text(json.dumps(report, indent=1))
        print(json.dumps(report))
    finally:
        server.stop()
        if relay:
            relay.kill()
            device.shell(f"pkill -f 'nc -s 127.0.0.1 -p {RELAY}'")
        (args.out / "kodi.log").write_text(device.kodi_log())


if __name__ == "__main__":
    main()

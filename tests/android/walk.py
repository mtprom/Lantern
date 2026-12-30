#!/usr/bin/env python3
"""Launch a Kodi-based APK and press remote-control keys until the home screen shows
(or a window given with --until-window).

Every key press that a person would have to make is counted. Results go to --out:
walk.json (events with times), NN-*.png, NN-*.xml, logcat.txt, kodi.log.

Exit status: 0 home reached (and within --max-interactions), 1 not reached, 3 too many keys.
"""
import argparse
import json
import os
import re
import sys
import time
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from device import Device  # noqa: E402

# Preferred answers on Android dialogs, in order. Matched on resource-id or text.
ACCEPT_IDS = ("permission_allow_button", "permission_allow_foreground_only_button", "button1")
ACCEPT_TEXT = ("allow", "continue", "ok", "yes")


def nodes(xml):
    if not xml:
        return []
    try:
        return [n.attrib for n in ET.fromstring(xml).iter("node")]
    except ET.ParseError:
        return []


def centre(n):
    x1, y1, x2, y2 = map(int, re.findall(r"-?\d+", n["bounds"]))
    return (x1 + x2) // 2, (y1 + y2) // 2


def describe(ns):
    return " | ".join(dict.fromkeys(n["text"].strip() for n in ns if n.get("text", "").strip()))


def find_target(ns):
    for i in ACCEPT_IDS:
        for n in ns:
            if n.get("resource-id", "").endswith("/" + i):
                return n
    clickable = [n for n in ns if n.get("clickable") == "true"]
    for t in ACCEPT_TEXT:
        for n in clickable:
            if n.get("text", "").strip().lower() == t:
                return n
    # Special-access pages ("all files access"): a switch row that is still off.
    if any(n.get("class", "").endswith("Switch") and n.get("checked") == "false" for n in ns):
        return next((n for n in clickable), None)
    return None


def next_key(ns, target):
    """Key a person would press now: OK when the target has focus, else move towards it."""
    focused = next((n for n in ns if n.get("focused") == "true"), None)
    if focused is None:
        return "DPAD_DOWN"
    fx, fy = centre(focused)
    tx, ty = centre(target)
    if focused is target or (fx, fy) == (tx, ty):
        return "DPAD_CENTER"
    if abs(ty - fy) > abs(tx - fx):
        return "DPAD_DOWN" if ty > fy else "DPAD_UP"
    return "DPAD_RIGHT" if tx > fx else "DPAD_LEFT"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--serial", default=os.environ.get("SERIAL", "emulator-5580"))
    ap.add_argument("--package", required=True)
    ap.add_argument("--activity", help="default: the package's leanback launcher activity")
    ap.add_argument("--out", required=True)
    ap.add_argument("--timeout", type=float, default=1800)
    ap.add_argument("--max-interactions", type=int, help="fail when more keys were needed")
    ap.add_argument("--until-window", type=int, action="append", default=[], metavar="ID",
                    help="also stop when this Kodi window is active (an add-on's own first-run screen)")
    ap.add_argument("--no-launch", action="store_true", help="attach to an app that is already running")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    d = Device(a.serial, a.package)
    events, keys, shot = [], [], [0]
    t0 = time.time()

    def record(kind, detail="", picture=True, xml=""):
        t = round(time.time() - t0, 1)
        ev = {"t": t, "event": kind, "detail": detail}
        if picture:
            shot[0] += 1
            base = f"{shot[0]:02d}-{re.sub(r'[^a-z0-9]+', '-', kind.lower())}"
            if d.screenshot(os.path.join(a.out, base + ".png")):
                ev["screenshot"] = base + ".png"
            if xml:
                with open(os.path.join(a.out, base + ".xml"), "w") as f:
                    f.write(xml)
        events.append(ev)
        print(f"{t:8.1f}s  {kind}: {detail}", flush=True)

    if not a.no_launch:
        d.shell("logcat -c")
        d.shell(f"am force-stop {a.package}")
        comp = a.activity and f"{a.package}/{a.activity}"
        if not comp:
            for cat in ("LEANBACK_LAUNCHER", "LAUNCHER"):
                out = d.shell("cmd package resolve-activity --brief -a android.intent.action.MAIN "
                              f"-c android.intent.category.{cat} {a.package}").strip().splitlines()
                if out and "/" in out[-1]:
                    comp = out[-1].strip()
                    break
        if not comp:
            print("no launcher activity", file=sys.stderr)
            return 1
        t0 = time.time()
        record("launch", comp + " " + " ".join(d.shell(f"am start -n {comp}").split()), picture=False)

    last, ok, seen_pid = None, False, False
    while time.time() - t0 < a.timeout:
        ok, how = d.home_reached()
        if not ok and a.until_window:
            w = d.kodi_window()
            if w and w["id"] in a.until_window:
                record("target window", f"{w['id']} {w['label']}")
                break
        if ok:
            record("home", how)
            break
        pkg, act = d.focus()
        pid = d.pid()
        seen_pid = seen_pid or bool(pid)
        if seen_pid and not pid:
            record("process died", f"focus {pkg}/{act}")
            break
        native = pkg == a.package and act and act.endswith(".Main")
        xml = "" if native else d.ui_xml()
        ns = nodes(xml)
        sig = (pkg, act, re.sub(r"\d+", "#", describe(ns)))
        if sig != last:
            record("screen", f"{pkg}/{act} {describe(ns)[:300]}", xml=xml)
            last = sig
        target = find_target(ns)
        if target is None:
            time.sleep(8 if act and act.endswith(".Splash") else 2)  # unpacking: polling steals its CPU
            continue
        k = next_key(ns, target)
        d.key(k)
        keys.append({"t": round(time.time() - t0, 1), "key": k, "screen": f"{pkg}/{act}",
                     "target": target.get("text") or target.get("resource-id")})
        record("key", f"{k} towards {keys[-1]['target']!r}", picture=False)
        time.sleep(1.5)
    else:
        record("timeout", f"after {a.timeout}s")

    window = d.wait(d.kodi_window, 90) if d.pid() else None   # JSON-RPC comes up after Home.xml
    ok = ok or bool(window and window["id"] in a.until_window)
    result = {"package": a.package, "reached": ok, "window": window, "interactions": len(keys),
              "confirm_presses": sum(k["key"] == "DPAD_CENTER" for k in keys),
              "seconds": round(time.time() - t0, 1), "keys": keys, "events": events,
              "timing_note": "Emulated timings do not predict device timings."}
    with open(os.path.join(a.out, "walk.json"), "w") as f:
        json.dump(result, f, indent=1)
    with open(os.path.join(a.out, "logcat.txt"), "w") as f:
        f.write(d.shell("logcat -d -v time", timeout=300))
    with open(os.path.join(a.out, "kodi.log"), "w") as f:
        f.write(d.kodi_log())
    print(f"reached={ok} window={window} interactions={len(keys)} seconds={result['seconds']} out={a.out}")
    if not ok:
        return 1
    if a.max_interactions is not None and len(keys) > a.max_interactions:
        print(f"needed {len(keys)} key presses, allowed {a.max_interactions}", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())

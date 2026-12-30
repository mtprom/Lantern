#!/usr/bin/env bash
# Shut the guest down cleanly, then stop the emulator started by boot.sh.
set -euo pipefail
. "$(cd "$(dirname "$0")" && pwd)/env.sh"
pidfile="$EMU_DIR/$EMU_AVD.pid"
[ -f "$pidfile" ] && kill -0 "$(cat "$pidfile")" 2>/dev/null || { echo "not running"; exit 0; }
pid="$(cat "$pidfile")"
timeout 30 adb -s "$SERIAL" shell sync || true
kill "$pid"
for _ in $(seq 60); do kill -0 "$pid" 2>/dev/null || { rm -f "$pidfile"; echo stopped; exit 0; }; sleep 1; done
echo "pid $pid did not stop" >&2; exit 1

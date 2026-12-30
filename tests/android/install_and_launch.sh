#!/usr/bin/env bash
# install_and_launch.sh APK [PACKAGE] [OUTDIR] [walk.py options...]
# Clean-installs the APK, then lets walk.py launch it and walk to the home screen.
# KEEP_DATA=1 upgrades in place instead of wiping.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"; . "$here/env.sh"
apk="${1:?usage: install_and_launch.sh APK [PACKAGE] [OUTDIR] [walk options]}"
aapt="$(ls -d "$ANDROID_HOME"/build-tools/*/aapt2 | sort -V | tail -1)"
pkg="${2:-$("$aapt" dump packagename "$apk")}"
out="${3:-$EMU_DIR/run-$pkg}"
shift; [ $# -gt 0 ] && shift; [ $# -gt 0 ] && shift
mkdir -p "$out"
if [ "${KEEP_DATA:-0}" != 1 ] && adb_ shell pm path "$pkg" 2>/dev/null | grep -q '^package:'; then
  adb_ uninstall "$pkg"
fi
# push + pm install: no streaming timeouts on a slow emulator.
remote="/data/local/tmp/under-test.apk"
t=$SECONDS
adb_ push "$apk" "$remote"
adb_ shell pm install -r "$remote" | tee "$out/install.txt"
adb_ shell rm -f "$remote"
grep -q '^Success' "$out/install.txt"
echo "installed $pkg in $((SECONDS-t))s"
exec python3 "$here/walk.py" --serial "$SERIAL" --package "$pkg" --out "$out" "$@"

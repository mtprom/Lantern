#!/usr/bin/env bash
# disk_state.sh save|restore|delete NAME, or list. Copies the AVD's writable disks while it is stopped.
set -euo pipefail
. "$(cd "$(dirname "$0")" && pwd)/env.sh"
op="${1:?save|restore|delete|list}" name="${2:-}"
avd="$ANDROID_AVD_HOME/$EMU_AVD.avd" root="$EMU_DIR/states/$EMU_AVD"
[ "$op" = list ] && { ls "$root" 2>/dev/null || true; exit 0; }
[[ "$name" =~ ^[A-Za-z0-9._-]+$ && "$name" != .* ]] || { echo "bad state name '$name'" >&2; exit 2; }
if [ "$op" != delete ] && [ -f "$EMU_DIR/$EMU_AVD.pid" ] && kill -0 "$(cat "$EMU_DIR/$EMU_AVD.pid")" 2>/dev/null; then
  echo "emulator is running; use stop.sh first" >&2; exit 1; fi
case "$op" in
  save) rm -rf "${root:?}/$name"; mkdir -p "$root/$name"
        cp --sparse=always "$avd"/*.img "$avd"/*.qcow2 "$root/$name/";;
  restore) [ -d "$root/$name" ] || { echo "no state $name" >&2; exit 1; }
        cp --sparse=always "$root/$name"/* "$avd/";;
  delete) rm -rf "${root:?}/$name";;
  *) echo "unknown $op" >&2; exit 2;;
esac

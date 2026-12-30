#!/usr/bin/env bash
# Boot (or reuse) a headless Android TV emulator and wait until it is usable.
#   boot.sh [--no-wait] [--restore NAME]
# Uses KVM when /dev/kvm is writable, software emulation otherwise.
# --restore starts from a disk state saved by disk_state.sh. Emulator RAM snapshots save but do
# not load under software emulation ("Error -22 while loading VM state"), so they are not used.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"; . "$here/env.sh"
wait=1 restore=""
while [ $# -gt 0 ]; do case "$1" in
  --no-wait) wait=0;; --restore) restore="${2:?--restore needs a name}"; shift;;
  *) echo "unknown option $1" >&2; exit 2;; esac; shift; done
[ -z "$restore" ] || "$here/disk_state.sh" restore "$restore"
mkdir -p "$ANDROID_AVD_HOME"
log="$EMU_DIR/$EMU_AVD.log" pidfile="$EMU_DIR/$EMU_AVD.pid"

if [ ! -d "$ANDROID_AVD_HOME/$EMU_AVD.avd" ]; then
  echo no | "$ANDROID_HOME/cmdline-tools/latest/bin/avdmanager" create avd \
    -n "$EMU_AVD" -k "$EMU_IMAGE" -d tv_1080p >/dev/null 2>&1
  cfg="$ANDROID_AVD_HOME/$EMU_AVD.avd/config.ini"
  sed -i -e '/^hw.lcd.\(width\|height\|density\)=/d' -e '/^disk.dataPartition.size=/d' \
    -e '/^hw.gpu.enabled=/d' -e '/^hw.keyboard=/d' -e '/^hw.camera/d' -e '/^showDeviceFrame=/d' "$cfg"
  cat >>"$cfg" <<C
hw.lcd.width=${EMU_SKIN%x*}
hw.lcd.height=${EMU_SKIN#*x}
hw.lcd.density=213
disk.dataPartition.size=3G
hw.gpu.enabled=yes
hw.keyboard=yes
showDeviceFrame=no
C
fi

if [ -f "$pidfile" ] && kill -0 "$(cat "$pidfile")" 2>/dev/null; then
  echo "already running, pid $(cat "$pidfile")"
else
  if [ -w /dev/kvm ]; then accel=on; budget=300; else
    accel=off; budget="${BOOT_BUDGET:-3600}"
    # Emulator 37 refuses -accel off without this explicit opt-in.
    export ANDROID_I_WANT_MY_TCG=yes
  fi
  extra=(); [ -n "${EMU_EXTRA:-}" ] && read -r -a extra <<<"$EMU_EXTRA"
  nohup nice -n 5 "$ANDROID_HOME/emulator/emulator" -avd "$EMU_AVD" -port "$EMU_PORT" \
    -no-window -accel "$accel" -gpu "$EMU_GPU" -no-audio -no-boot-anim -no-metrics -no-snapshot \
    -memory "$EMU_RAM" -cores "$EMU_CORES" -skin "$EMU_SKIN" -camera-back none \
    ${extra[@]+"${extra[@]}"} >"$log" 2>&1 </dev/null &
  echo $! >"$pidfile"
  echo "started pid $! accel=$accel log=$log"
fi
[ "$wait" = 1 ] || exit 0

start=$SECONDS
while :; do
  kill -0 "$(cat "$pidfile")" 2>/dev/null || { echo "emulator exited" >&2; tail -30 "$log" >&2; exit 1; }
  if [ "$(timeout 20 adb -s "$SERIAL" shell getprop sys.boot_completed 2>/dev/null | tr -d '\r')" = 1 ] &&
     timeout 60 adb -s "$SERIAL" shell pm path android 2>/dev/null | grep -q '^package:'; then break; fi
  [ $((SECONDS-start)) -lt "${budget:-3600}" ] || { echo "not booted after ${budget}s" >&2; exit 1; }
  sleep 5
done
echo "booted after $((SECONDS-start))s, serial $SERIAL"
# Idempotent guest tuning: heavy Google apps starve a software-emulated guest.
adb_ shell 'for k in window_animation_scale transition_animation_scale animator_duration_scale; do
  settings put global $k 0; done
  settings put global hide_error_dialogs 1; settings put secure screensaver_enabled 0
  settings put system screen_off_timeout 2147483647; settings put global package_verifier_enable 0
  for p in com.android.vending com.google.android.gms com.google.android.youtube.tv com.google.android.katniss \
    com.google.android.play.games com.google.android.tvrecommendations com.google.android.backdrop \
    com.google.android.tts com.google.android.apps.mediashell com.google.android.configupdater \
    com.google.android.tv.bugreportsender com.google.android.tv.remote.service \
    com.google.android.inputmethod.latin com.android.printspooler; do
    pm disable-user --user 0 $p; done' >/dev/null 2>&1 || true
# The guest sees the emulator's access point but does not join it by itself. Without this it has
# no IPv4 address; with it, the host is 10.0.2.2.
for _ in $(seq 24); do
  ip="$(adb_ shell ip -4 addr show wlan0 | sed -n 's/.*inet \([0-9.]*\).*/\1/p')"
  [ -z "$ip" ] || break
  adb_ shell cmd wifi connect-network AndroidWifi open >/dev/null 2>&1 || true
  sleep 10
done
echo "guest IPv4: ${ip:-none, network tests will fail}"

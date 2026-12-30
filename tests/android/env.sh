# Shared defaults, sourced by the other scripts. Override any of them in the environment.
export ANDROID_HOME="${ANDROID_HOME:-/opt/android-sdk}"
export EMU_DIR="${EMU_DIR:-/tmp/emu}"
export ANDROID_AVD_HOME="${ANDROID_AVD_HOME:-$EMU_DIR/avd}"
export EMU_IMAGE="${EMU_IMAGE:-system-images;android-31;android-tv;x86}"
export EMU_AVD="${EMU_AVD:-tv31}"
export EMU_PORT="${EMU_PORT:-5580}"
export EMU_RAM="${EMU_RAM:-2560}"
export EMU_CORES="${EMU_CORES:-2}"
export EMU_SKIN="${EMU_SKIN:-1280x720}"
export EMU_GPU="${EMU_GPU:-swiftshader_indirect}"
export SERIAL="${SERIAL:-emulator-$EMU_PORT}"
export PATH="$ANDROID_HOME/platform-tools:$PATH"
adb_() { adb -s "$SERIAL" "$@"; }

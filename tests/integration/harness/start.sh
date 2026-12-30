#!/bin/sh
# Runs a Kodi binary from a build folder, as /usr/bin/kodi does for an installed one: exit code 65 means "start again".
# Kodi looks for libraries and helpers in KODI_BIN_HOME, and for the xrandr helper under the name of the app. The build
# calls it kodi-xrandr whatever the app is called, so make a folder with links.
ulimit -c unlimited
build=$(dirname "$LANTERN_KODI_BINARY")
export KODI_BIN_HOME="$HOME/bin"
mkdir -p "$KODI_BIN_HOME"
ln -sfn "$build/system" "$KODI_BIN_HOME/system"
for name in kodi lantern; do ln -sfn "$build/kodi-xrandr" "$KODI_BIN_HOME/$name-xrandr"; done
status=65
while [ "$status" -eq 65 ]; do
    "$LANTERN_KODI_BINARY" "$@"
    status=$?
done
exit "$status"

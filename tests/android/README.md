# Android tests

Uses KVM when present, software emulation otherwise. Defaults are in `env.sh` (serial `emulator-5580`, state in `/tmp/emu`).

    ./boot.sh [--restore clean|stock-kodi-21.3]   # 4 to 5 minutes without KVM, about 25 the first time
    ./install_and_launch.sh APK [PACKAGE] [OUTDIR] [walk options]
    ./walk.py --package PKG --out DIR [--until-window ID] [--max-interactions N]
    ./playback.py --package PKG --out DIR [--url http://10.0.2.2:PORT/file]
    python3 pair_and_play.py --out DIR --dav      # the app must be running and unconfigured
    python3 home_and_live_tv.py --out DIR         # after that
    ./stop.sh; ./disk_state.sh save|restore|delete NAME; ./disk_state.sh list
    pytest test_walk.py                           # host only

`walk.py` presses the keys a person would, counts them, and saves screenshots, UI dumps, logcat and kodi.log.
Exit: 0 reached, 1 not reached, 3 more keys than `--max-interactions`. If our first-run screen opens over home, pass its
window id with `--until-window`, because `home` means Kodi window 10000 is active.
`device.py` has `assert_home_reached` and `assert_playback_started` (the player clock must advance).
The guest reaches a server on the host at 10.0.2.2. To reach one in the guest, use `adb forward`.

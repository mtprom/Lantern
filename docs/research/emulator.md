# Android TV emulator without KVM

Measured on 2026-12-29 on the shared 4-core build machine, emulator 37.3.10, image
`system-images;android-31;android-tv;x86`, stock Kodi 21.3 x86 (32-bit).

**Result:** it works. Android 12 TV boots under software emulation, Kodi reaches its home screen, and video plays.
Emulated timings do not predict device timings; use them only to compare two builds on the same machine.

## What it took

* Emulator 37 refuses `-accel off` unless `ANDROID_I_WANT_MY_TCG=yes` is set. Its own error message says so.
* First boot: about 24 minutes, with an arm64 compile competing. adb reports `offline` nearly all of that time.
  Later boots: 4 to 5 minutes (236, 240, 264, 273, 275 s).
* RAM snapshots save but do not load: `error while loading state for instance 0x0 of device 'ram'`, `Error -22 while
  loading VM state`. `disk_state.sh` copies the AVD's disks instead.
* The guest does not join the emulator's access point, so it has no IPv4 address. `boot.sh` joins `AndroidWifi`; the guest
  is then 10.0.2.16 and the host 10.0.2.2.
* The image accepts x86 only. The official 22.0rc2 arm64 and armv7 APKs fail with `INSTALL_FAILED_NO_MATCHING_ABIS`.
  Testing our app here needs an x86 build, or a repack of the 21.3 x86 APK.

## Stock first run, launch to home

Three OK presses, no navigation, the same in two clean installs:

| Screen | Press |
|---|---|
| Kodi: "requires access to your device media and files ... or Kodi will exit" | continue |
| Android: "Allow Kodi to record audio?" | While using the app |
| Android: "Allow Kodi to access photos and media on your device?" | Allow |

Opening the app from the launcher is not counted. Pictures: `tests/android/baseline/stock-21.3-api31.jpg`.

| Emulated timing | Run 1 | Run 2 |
|---|---|---|
| APK install | 110 s | 85 s |
| Unpacking assets (`apk:` line to `START .Main`) | 510 s | 185 s |
| `START .Main` to `Loading skin file: Home.xml` | 44 s | 19 s |
| Launch to home detected | 668 s | 280 s |

Run 1 shared the CPU with the compile and with frequent uiautomator dumps, so the two runs are not comparable. In both,
unpacking was the longest step. A second launch reached home in 50 s with no presses.

## Stock home to playback, local file

One run, remote keys only: 29 presses, 11 of them OK, with no scraper chosen and the file in `/sdcard/Movies`. That is the
total after removing a three-key detour of the operator. Seven of the presses are scrolling to the `Movies` folder. Order: Enter
files section, Files, Add videos, Browse, External storage, Movies, OK, OK, Set content OK, Movies, file. Launch to
playback is therefore 32 presses. A network share needs more (server, user name, password) and was not measured.

## Graphics and playback

* `GL_RENDERER = Android Emulator OpenGL ES Translator (Google SwiftShader)`, OpenGL ES 3.0. Estuary renders correctly.
* H.264 320x180 at 12 fps plays at a clock rate of 0.99 to 1.01, from local storage and over HTTP, with the picture on screen.
* Decoding was FFmpeg software (`ff-h264`): `CDVDVideoCodecAndroidMediaCodec::Open Failed to create Android MediaCodec`.
  The image only has `OMX.google.*` decoders. Hardware decoding, HDR, refresh rate switching and passthrough need a device.
* `OutputPicture - failed to configure renderer` appears once at start, after a configure timeout, and playback recovers.

## Not covered

* Android 13 and later. `Splash.java.in` (22.0rc2) opens the "all files access" settings page there instead of the last
  dialog, so the stock count will differ. Not measured: a second image would have passed the disk limit.
* Kodi 22 at run time, larger video, and any image other than API 31.

## Evidence for the scripts

* JSON-RPC on TCP 9090 answers through `adb forward` with default settings, so no web server is needed.
* `kodi.log` can still be the previous run's just after a relaunch and gave a false "home" once. `device.py` therefore uses
  JSON-RPC, or logcat filtered by the running pid.

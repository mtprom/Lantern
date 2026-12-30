# Test plan for a physical device

The emulator has software graphics and no hardware video decoder, so speed, video decoding, HDR, sound and real remotes are untested.

## Before you start

* Pick the APK: `lantern-arm64-v8a-source.apk` for 64-bit Android, `lantern-armeabi-v7a-source.apk` for 32-bit. Many Fire TV sticks and
  cheaper Google TV devices are 32-bit even with a 64-bit chip. `adb shell getprop ro.product.cpu.abilist` tells.
* The APKs are signed with a throwaway test key, so a later build signed with another key needs an uninstall first.
* On the TV: turn on developer options and USB or network debugging. Then `adb connect <tv address>` and `adb install <apk>`.
* It installs next to the official Kodi and does not touch its data.

## Run 1: clean install (most important)

1. Start a stopwatch when you open the app. Note the time to the "Getting ready" page and to the setup screen.
2. Count every prompt and every press on the remote. Expected: no prompts up to Android 16, one local network prompt on Android 17.
3. Scan the QR code, add a folder with a login, tick "Start playing when it is ready". Expected: video without touching the remote.
4. Check that the phone page ends with "Your media is on the TV".
5. Leave the app, open it again. Expected: straight to Home, library filled.

## Run 2: what the emulator could not show

| Check | Pass |
| --- | --- |
| 4K HEVC and H.264 film | smooth, and the player's codec information (press `O` on a keyboard) names MediaCodec |
| HDR10 or Dolby Vision, if the TV has it | the TV switches mode |
| Surround sound through a receiver | the receiver shows the format |
| Home button during playback, then return | the app resumes or restarts cleanly |
| TV asleep overnight, then wake | the app and the network share still work |
| Voice button in the keyboard | the microphone prompt appears only now |
| Add a USB drive or local folder | the file access prompt appears only now, and refusing it does no harm |

## Run 3: failure paths

Wrong password. NAS switched off. Phone on mobile data. Power cut during "Preparing for first run". Install the same APK over itself. Less
than 500 MB of free storage.

## Collecting evidence

```
adb logcat -d > logcat.txt
adb shell cat /sdcard/Android/data/app.lantern.tv/files/.kodi/temp/lantern.log > lantern.log
```

Some devices with Android 11 or later refuse the second command. `lantern.log` should hold no password, but it does hold server and file names.

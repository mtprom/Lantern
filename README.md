# Lantern

Lantern is a media player for Android TV, Google TV and Fire TV. It plays the films, series and music you already have, from a
computer or NAS on your network, a web server or the device itself. It is a modified version of Kodi 22 with a simpler start.

Powered by Kodi. Not approved by or associated with the XBMC Foundation.

Lantern contains no media, no sources and no third-party streaming add-ons. You add your own.

## Status

This is an early test version. It was tested on a Linux build and on an Android TV emulator. It has not been tested on a physical
device. Expect problems, and please report them under Issues.

## Which file to install

| File | For |
| --- | --- |
| `lantern-tv.apk` | every supported device. It holds the 32-bit and the 64-bit version, and Android picks the right one |
| `lantern-tv-arm64.apk` | smaller download for 64-bit Android |
| `lantern-tv-arm32.apk` | smaller download for 32-bit Android, which most Fire TV sticks run |

If you are not sure, take `lantern-tv.apk`. You need Android 7 or later and about 500 MB of free space. Fire TV sticks with Vega OS
cannot run Android apps, so Lantern does not work on them.

## Install with Downloader

1. On the TV, install the app Downloader from the app store and open it.
2. Allow Downloader to install unknown apps. On Fire TV this is under Settings, My Fire TV, Developer options.
3. Enter this address: `https://github.com/mtprom/lantern/releases/latest/download/lantern-tv.apk`
4. Choose Install when the download ends.

## Install with adb

Turn on USB or network debugging on the TV, then run on your computer:

```
adb connect TV_ADDRESS
adb install lantern-tv.apk
```

To update, install the newer file over the old one. Your library stays. Lantern installs next to Kodi and does not touch its data.

## First start

1. Open Lantern. The first start unpacks files and can take a few minutes.
2. The setup screen shows a QR code and the shared folders it found on your network.
3. Scan the code with your phone and enter the address of your folder, or pick a folder with the remote.
4. Lantern checks the folder, adds it and looks up titles. You can start watching while it works.

## What it does

* The home screen starts with Continue Watching, then your films and series.
* Setup happens on your phone, without typing on the TV.
* Live TV plays an M3U playlist that you provide.
* If your own library has several copies of a title, it prefers one in 1080p and one with English subtitles. When you continue a title it
  picks the copy you were watching or one named like it.
* The colours are purple, with several themes to choose from.

## Limits

* No test on a physical device yet: speed, hardware decoding, HDR, surround sound and real remotes are unknown.
* Titles and pictures come from TMDB, so the TV contacts TMDB's servers. Without internet the file names are used.
* DVD decryption is not included.

This product uses the TMDB API but is not endorsed or certified by TMDB.

## Check a download

Each release has a `SHA256SUMS` file. The APK is signed with one key, whose certificate hash is in
`distro/release/signing-certificate.sha256`:

```
apksigner verify --print-certs lantern-tv.apk
```

## Build it yourself

`tools/lantern` builds the app. Start with [docs/BUILDING.md](docs/BUILDING.md), then [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and
[docs/TESTING.md](docs/TESTING.md). A build of your own is signed with a key of your own, so uninstall Lantern before you install it.

## Licence

GNU General Public License, version 3 or later. Many files may also be used under version 2 or later, see
[docs/LICENSE.md](docs/LICENSE.md) and [NOTICE](NOTICE). The complete source of each release is attached to it as
`lantern-source.tar.gz`.

# Lantern

This personal build of Lantern for Android TV, Google TV and Fire TV bundles Umbrella, CocoScrapers
and their required Python modules. See `distro/addons/lock.json` for exact versions and sources.
The public 0.1.0 release predates these changes. Use the matching APK for this source tree.

Powered by Kodi. Not approved by or associated with the XBMC Foundation.

## Installation

The universal `lantern.apk` includes 32-bit and 64-bit ARM libraries. Android 7 or later is required.
Fire TV devices running Vega OS cannot install Android apps. An update requires the same signing key
as the copy already installed. A test-signed APK cannot replace the published application.

## First start

1. Connect TorBox with the on-screen device code or QR code.
2. Connect Trakt to sync your lists and progress. Either connection can be completed later under Settings → Accounts.
3. Check playback preferences. Automatic playback uses cached TorBox results and prefers 1080p.
   English subtitle availability improves a source's rank. Subtitles start off.
4. Open a title for details and source selection, or resume from Continue Watching.
   Hold OK on a Continue Watching card to hide it without clearing your progress.

Movies and TV Shows open category rows with filterable grids. My Lists uses Trakt. The streaming-service
filter uses US availability. Search includes recent queries. To add an M3U playlist, open Settings → Live TV.
Once configured, Live TV appears on Home. Use only sources you have permission to access.

## Maintenance

Settings → Providers opens CocoScrapers. Settings → Advanced contains diagnostic settings and a manual
bundle update check. Keep the paired add-on versions together. Replacing them with stock ZIPs can remove
the custom routes. Account tokens belong on the device and must stay out of logs and releases.
During playback TorBox may keep cloud entries. Disconnecting TorBox clears local credentials.

## Limits

* No test on a physical device yet: speed, hardware decoding, HDR, surround sound and real remotes are unknown.
* Titles and pictures come from TMDB, so the TV contacts TMDB's servers. Cached rows may remain visible offline.
* DVD decryption is not included.

This product uses the TMDB API but is not endorsed or certified by TMDB.

## Check a download

Each release has a `SHA256SUMS` file. The APK is signed with one key, whose certificate hash is in
`distro/release/signing-certificate.sha256`:

```
apksigner verify --print-certs lantern.apk
```

## Build it yourself

`tools/lantern` builds the app. Start with [docs/BUILDING.md](docs/BUILDING.md), then [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and
[docs/TESTING.md](docs/TESTING.md). A build of your own is signed with a key of your own, so uninstall Lantern before you install it.

## Licence

GNU General Public License, version 3 or later. Many files may also be used under version 2 or later, see
[docs/LICENSE.md](docs/LICENSE.md) and [NOTICE](NOTICE). The complete source of each release is attached to it as
`lantern-source.tar.gz`.

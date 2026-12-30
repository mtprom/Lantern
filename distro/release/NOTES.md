# Lantern 0.2.0

Lantern now opens directly into movie and TV browsing. The Mauve home screen keeps Continue Watching first, removes the top-left wordmark and hides empty rows.

## Changes

- Browse movies and TV shows by category, filter poster grids, search titles and open details, seasons and episodes.
- Connect TorBox and Trakt from the TV using a phone. Skip either prompt and return through Settings → Accounts.
- Use My Lists for Trakt history, watchlists, recommendations and saved lists. Hold OK on a Continue Watching card to hide it.
- Umbrella 6.8.05 and CocoScrapers 1.0.32 are bundled. Automatic selection prefers cached 1080p sources with evidence of English subtitles. Subtitles start off. Use Choose source for manual selection.
- Change audio and subtitles from the player. Cancel the next-episode countdown with Back.
- Add an M3U playlist in Settings → Live TV. Live TV then appears on Home. Previously saved playlists are retained on a same-key update.
- The original shared-folder wizard and local library rows are no longer on the home screen. Existing library data is retained on update.

## Installation

Use the universal `lantern.apk` on ARM Android TV or Fire OS with Android 7 or newer. Vega OS is unsupported. Install over an older copy only when both APKs have the same signer. Uninstalling clears app data.

After publication the Downloader address is [lantern.apk](https://github.com/mtprom/lantern/releases/latest/download/lantern.apk). Before publication this address still points to the previous release.

## Limits

Use only content you are authorized to access. The service availability filter uses the US catalog. Trailer links open through Android. TorBox cloud entries may remain after playback. The three automatic attempts cover source resolution. Device decoder errors can still require manual selection. Intro and credits controls depend on timing data.

Physical Fire TV hardware, live account sync and authenticated TorBox playback still need validation. This build uses upstream service client keys. Availability depends on the providers.

Powered by Kodi 22.0rc2. Not approved by or associated with the XBMC Foundation. The corresponding source is in `lantern-source.tar.gz`. See `NOTICE` and `docs/LICENSE.md` for licenses.

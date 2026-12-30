# Architecture and contracts

## Streaming home in 0.2

The Estuary overlay loads eight dynamic rows from `plugin.video.lantern`. The add-on caches public and per-account responses in the profile. It sends single-use request IDs through the home window to Umbrella, which performs catalog and account operations in its own interpreter. The setup service tracks row selection, removed cards and Live TV availability. A separate flag records completion of streaming setup so an existing folder profile can upgrade without losing its playlist.

The build resolves add-on versions from `distro/addons/lock.json`. The vendor and playback modules in `tools/lanternlib` adapt the pinned sources before packaging. Keep those hooks and the add-on versions together. Settings → Advanced checks for complete bundle updates.

The original provisioning and library internals below remain for compatibility. The main streaming interface replaces the original local-media navigation.

## Original platform

Working name: **Lantern**, package `app.lantern.tv`. Both live in `distro/distro.json` and must not be hard coded elsewhere
(add-on ids are the one exception). "Kodi" is a trademark of the XBMC Foundation, so a modified build carries its own name and
artwork and shows "Powered by Kodi", without claiming approval, only in About and licence text.

Base: Kodi 22.0rc2 "Piers", GPL-2.0-or-later. Minimum Android API 24.

## Layers

1. `distro/` declarative description: `distro.json`, `overlay/` (files copied over Kodi's asset root), `patches/` (numbered
   `git format-patch` series against the Kodi tag), licences.
2. `android/` Java that replaces Kodi's launch path. No dialog before first frame, no storage or microphone permission at launch.
3. `addons/service.lantern.setup/` Python service bundled in the APK and listed in `system/addon-manifest.xml`.
   Runs at login, owns first-run setup, pairing, and applying provisioning profiles.
4. `tools/` build pipeline. Two back ends share 1 and 3:
   * `source`: compile Kodi with the patch series (the real distribution).
   * `repack`: official APK + overlay + replaced launcher (fast, no NDK; for evaluation, never for release: no native patches).
5. `tests/` unit tests (plain pytest, no Kodi), integration tests against a real headless Kodi, Android tests.

## Provisioning profile (the central contract)

`distro/profile.schema.json` is normative. Shape:

```json
{
  "version": 1,
  "name": "Living room",
  "sources": [
    {"name": "Movies", "url": "smb://nas/movies/", "content": "movies",
     "username": "u", "password": "p"}
  ],
  "settings": {"locale.language": "resource.language.en_gb"},
  "autoplay": null
}
```

`content` is `movies | tvshows | musicvideos | music | mixed`. `url` schemes: smb, nfs, dav, davs, http, https, sftp is not
supported (needs a binary add-on). Credentials are separate fields, never embedded in `url` (reject userinfo). They are written to
Kodi's `passwords.xml`, never to logs. `settings` keys must be on an allow list in the add-on.

Ways a profile arrives, in priority order:
1. `special://profile/addon_data/service.lantern.setup/inbox/*.json` (adb push, MDM, or the Android intent bridge). Consumed once,
   then deleted.
2. `special://xbmc/system/lantern/profile.json` baked in at build time. Applied once per content hash.
3. Phone pairing over the LAN: the TV shows a QR code and a code, the add-on serves a page, the phone submits.
4. On-TV: network shares found by discovery, one press to accept.

Applying is idempotent and transactional: validate everything, probe each source, then write. A failed probe never leaves a half
configured source.

State file: `addon_data/service.lantern.setup/state.json` `{ "version":1, "phase":"new|configured", "applied":[sha256...] }`.

## Add-on module boundaries

`resources/lib/lantern/`
* `profile.py` parse + validate. Pure.
* `apply.py` plan + apply through a `KodiPort` interface. Pure except via the port.
* `kodiport.py` the only module importing xbmc*. JSON-RPC, files, DB content assignment.
* `pairing/server.py` LAN HTTP server, token + code, rate limit. Pure stdlib.
* `discovery/` SMB/NFS/WebDAV/mDNS discovery. Pure stdlib.
* `ui.py` WindowXML first-run screen.
* `service.py` orchestration.

Other modules of the add-on: `versions.py` (which copy is best), `probe.py` (reads size and subtitle languages from a Matroska
file), `watching.py` (what Continue Watching holds), `home.py` (keeps the row and the default copies up to date).

## Home screen

`skin.estuary/xml/Home.xml` and `Includes_Lantern.xml` replace Estuary's home. Kodi draws it without Python, so it is there at once.

* Continue Watching (list 50) shows up to 12 cards from the skin settings `cw.N.path`, `.title`, `.left` and so on. `home.py` writes
  them after a video stops and after a scan. Kodi keeps them, so the row is filled at the next start before the add-on runs.
* A card is a film stopped half way, an episode stopped half way, or the next episode of a series.
* Removing a card (button, or long press or Menu on the card) notes the title and when it was last played in `copies.json`. The file,
  its position and its watched mark stay. The card returns when the title is played again.
* Lists 51 and 52 are Kodi's own recently added films and episodes. `Home.steady()` keeps the focus on something while rows come and go.

Which copy plays. Kodi 22 keeps copies of a film as versions of one title. `home.py` makes one of them the default (patch 0203): the copy
played last, or else 1080p before other sizes, then English subtitles that were found in the file or next to it, then what the file name
says. The next episode comes from the same folder and set as the last one if it is there, or else from the closest name. Kodi does not
group episodes, films with a full NFO file, or films it could not identify, so their copies stay visible as separate items.
None of this looks outside the library, and it is no interface for other add-ons.

Colours: `colors/defaults.xml` is Mauve. Violet, Plum and Indigo are under Settings, Interface, Skin, Colours. The names start with `ln_`.

The logo is `distro/branding/logo/mark.svg`. It is only on the launcher (icon, banner), the startup screen and the setup screen. A test
checks that. `lantern art` draws all pictures again after a change.

## Live TV

`plugin.video.lantern.tv` loads an M3U playlist when Live TV is opened, not before. The address comes from the phone page or a profile
(`live_tv`) and stays in the add-on's data on the device, because it often contains a login.

## Security rules

* The pairing server exists only while the setup screen is visible, binds to the LAN address, requires a code shown on the TV,
  and stops after success, timeout or repeated failures. After success it serves only the result of that job, for up to 60 s,
  even if the screen has closed.
* No remote code: a profile can never install add-ons, set repositories or run built-ins.
* No bundled third-party streaming sources and nothing that bypasses access control or DRM.
* Release signing keys never enter the repository; debug builds use a generated throwaway key.

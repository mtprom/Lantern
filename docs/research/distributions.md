# Existing distributions, forks and deployment tooling

Researched 2026-12-29. Source was read from shallow clones; commits are listed at the end. `kodi:` paths are in the Kodi 22.0rc2
checkout (`d686683`), other prefixes name the clone. Web pages were read through a summarising fetcher that sometimes served a
stored copy, so quotations from web pages should be checked against the page before being reused. "Inference" marks reasoning that
nobody has run.

## Findings that affect our design

1. Kodi 22 already has `VideoLibrary.SetSourceContent` over JSON-RPC, including a `refresh` flag that scans after binding
   (`kodi:xbmc/interfaces/json-rpc/schema/methods.json:5291`, `VideoLibrary.cpp:1015`). We need not write the video database for
   video content. There is still no method that adds a source; `Files.GetSources` is read only.
2. `system/settings/appliance.xml` is Kodi's own hook for distribution defaults. It is loaded last, after platform settings
   (`kodi:xbmc/settings/Settings.cpp:294-300`). LibreELEC and OSMC both use it.
3. Kodi 22 targets SDK 37 (`kodi:cmake/platform/android/android.cmake:7`), which makes local network access a runtime permission on
   Android 17. That covers accepting TCP connections, so it covers our pairing page as well as SMB and NFS.
4. Stock Kodi's first run can show three dialogs with permission requests behind them, and exits when storage is refused.
5. The stock Android library links libdvdcss, and the scrapers carry Team Kodi's API keys. See `../RELEASING.md`.

## 1. What existing projects do

### LibreELEC and CoreELEC

Seeding happens in layers, from build time to run time:

| Layer | Mechanism | Evidence |
|---|---|---|
| Setting defaults | `appliance.xml`, merged from package, project and device versions | `letv:packages/mediacenter/kodi/package.mk:432-436`, `config/appliance.xml` |
| Built-in add-ons | edits `system/addon-manifest.xml`: removes `service.xbmc.versioncheck`, adds its repository and settings add-on | `package.mk:452-460` |
| User files | copies `sources.xml` and `guisettings.xml` only if the user has none | `scripts/kodi-config` |
| Broken state | deletes zero-byte databases before launch | `scripts/kodi.sh` |
| Crash loops | after repeated crashes, starts with a clean profile and keeps the old one as `.kodi.FAILED` | `scripts/kodi.sh`, `scripts/kodi-safe-mode` |

The base patch series is small: 19 top-level patches, most of them a few lines of behaviour (online check, minimise, SIGTERM,
repository). CoreELEC's copy of that directory differs in three patches and adds one for the time zone. Both pin a Kodi commit, not a
branch. That is a good size to aim for.

The first-run wizard is in `service.libreelec.settings`. `lesettings:service.py:39` opens it when `wizard_completed` is unset. Each
module may provide `do_wizard()`, in the order network, system, services, about (`resources/lib/defaults.py:17`). It covers language,
hostname, time zone, network, SSH and Samba. It never asks for a media source, so the user still ends up in Kodi with an empty library.

Fragile parts in that code (`resources/lib/oeWindows.py`, `onClick`):

* a page is marked complete when it is shown, not when the user finishes it;
* it closes a Kodi dialog with a blind `SendClick(10100,11)`, which depends on another window's control id;
* the language is installed from the online repository at the end, polled for ten seconds, and only logged if it fails.

### OSMC

The walkthrough lives in `osmc:package/mediacenter-addon-osmc/src/service.osmc.settings/.../osmc_walkthru.py`. It skips the network
panel when the device is already online, which is worth copying. It asks for language, time zone, hostname, SSH, terms and skin.

OSMC had to patch Kodi's core to make this work: a walkthrough state in the application object and Python API (`all-030`, `all-031`),
no skin confirmation while it runs (`all-033`), no repository updates until it ends (`all-035`), and forced enabling of its add-ons
at start-up (`all-107`). Its patch directory has 109 files. Defaults are in `appliance.xml` (`all-114`), which enables the web server
with the fixed credentials `osmc`/`osmc`; do not copy that.

The walkthrough has trapped users: one release hung on the licence page, and the workaround was to create a marker file over SSH or by
mounting the SD card ([thread, solved](https://discourse.osmc.tv/t/solved-pi-3-stuck-on-licence-agreement-screen/13960?page=2)).

### Kodi on Android, and Android forks

Kodi's Java launcher unpacks the APK's assets, asks for permissions, then starts the native activity. SPMC and MrMC kept the same
design, including the storage request (`spmc:.../activities/Splash.java.in:125`, `mrmc:.../Splash.java.in:126`).

* **SPMC**: Android fork by Chris Browet (koying), who
  [ended it in March 2018 and joined MrMC](https://www.aftvnews.com/?p=28121). Last commit in our clone: 2018-02-02.
* **MrMC**: built Plex and Emby clients into the core. It signs in by showing a code for `plex.tv/link`
  (`mrmc:xbmc/services/plex/PlexServices.cpp:765`). Last public commit in our clone: 2019-11-18.

The public repositories of both stopped. Neither rebased a large native divergence indefinitely. That one or two people carried each
fork is the likely reason, but this is inference.

### Wizards and "builds"

We read OpenWizard (`openwizard`, last commit 2021-04-19) as a representative. It downloads a zip, wipes the profile, extracts the zip
over Kodi's home, resets the skin, enables add-ons and closes Kodi. Why this breaks:

* the wipe happens before extraction and the only check on the download is that it is not empty
  (`resources/libs/wizard.py:113-130`), so a truncated file leaves nothing to go back to;
* it writes Kodi's `Addons*.db` directly (`resources/libs/db.py:40-72`), and that schema and file name change between versions;
* it ends Kodi with `os._exit(1)` (`resources/libs/common/tools.py:423`) so that Kodi cannot save over the copied settings;
* a whole-profile snapshot mixes one person's paths, add-on versions and device settings, and cannot be merged with a user's changes.

Kodi's [trademark policy](https://kodi.wiki/view/Official:Trademark_Policy) also bars software that reconfigures Kodi or installs builds
from using its marks.

### Media-server add-ons

| | Finds the server | Signs in | Fills the library | Friction |
|---|---|---|---|---|
| Jellyfin for Kodi | UDP broadcast, port 7359 (`jfkodi:.../connection_manager.py:192`) | user list, manual, or Quick Connect | syncs into Kodi's database | asks "add-on or native mode" during setup (`helper/utils.py:466`) |
| JellyCon | same broadcast (`jellycon:.../server_detect.py`) | Quick Connect listed first when available | no sync, browses the server live | four-second listen plus fixed sleeps |
| PlexKodiConnect | GDM multicast (`pkc:.../plex_functions.py:18`) and plex.tv | PIN at plex.tv | wipes and rebuilds Kodi's database | several yes/no questions, edits `advancedsettings.xml` and `sources.xml`, restarts Kodi (`initialsetup.py:505-722`) |

JellyCon shows that skipping the sync gives the shortest route to playable content. PlexKodiConnect shows the opposite: questions the
user cannot answer yet, and a restart because files were edited behind Kodi's back.

## 2. Pairing by phone

**Quick Connect** ([documentation](https://jellyfin.org/docs/general/server/quick-connect)): the TV asks the server for a short public
code and a long private secret, shows the code, and polls with the secret. A signed-in phone approves the code. The code is useless
without the secret. Clients poll every five seconds for about five minutes (`jfkodi:.../connect.py:283-330`) or every second for one
minute (JellyCon). One minute is short for someone who has to find a phone. Jellyfin's Android TV app also prints the code in groups
of three.

This works because a trusted server sits between the devices. We have none, so the TV must be the server.

**NuvioTV** runs small HTTP servers on the TV and shows a QR code. It contains both a weak and a good version:

* `AddonConfigServer.kt` has no token. Anyone on the network can read the state and propose changes. Its safeguard is that the TV user
  must confirm each change.
* `UsenetSourcesConfigServer.kt:38-70` handles passwords. It puts a random 128-bit token in the QR link, requires it in a header,
  compares it in constant time, limits the body to 16 KB, and never sends saved passwords back. This is the closest match to our need.

**M3UAndroid** is the warning. The TV creates a six-digit PIN but publishes it in its mDNS record (`m3u:.../NsdDeviceManagerImpl.kt:94-103`),
its `/playlists/subscribe` endpoint does not check it, CORS allows any host, and credentials travel as query parameters
(`HttpServerImpl.kt`, `endpoint/Playlists.kt`).

**Moonlight** uses the PIN in a pairing exchange and then pins the server's certificate
(`moonlight:.../PairingManager.java:107-189`). A browser page cannot do this without a certificate the phone trusts.

Lessons for our page:

1. Put a 128-bit token in the QR link, after `#` so it is not sent in the request line, and send it back in a header.
2. The typed code is the weak path. Bind it to one session, allow few attempts, and exchange it for a token.
3. Check the `Host` and `Origin` headers, send no CORS headers, and accept JSON only. This limits other web pages and DNS rebinding.
4. Show on the TV what was received and from which device. Never return stored passwords.
5. Plain HTTP exposes the share password to someone sniffing the network. Say so in the threat model.
   Encrypting in page JavaScript would stop passive capture but not an active attacker.
6. Allow at least five minutes, extend while the phone is active, and always show the address as text for people without a scanner.
7. Choose the address by route. Nuvio tries Wi-Fi first (`DeviceIpAddress.kt`), which is wrong on a TV using Ethernet with Wi-Fi on.

## 3. Upstream issues and pull requests

State was read from GitHub's search API on 2026-12-29 unless marked "page", which means it came from the web page.

### Storage permission

| Item | State | Point |
|---|---|---|
| [#21229](https://github.com/xbmc/xbmc/pull/21229) SDK 30 and all files access | closed, not merged | first move to `MANAGE_EXTERNAL_STORAGE` |
| [#21427](https://github.com/xbmc/xbmc/pull/21427) separate Play build | closed, not merged | build without the permission; network shares unaffected |
| [#22874](https://github.com/xbmc/xbmc/pull/22874), [#26688](https://github.com/xbmc/xbmc/pull/26688) log granted permissions | merged | diagnostics only |
| [#27044](https://github.com/xbmc/xbmc/pull/27044) media permissions on Android 13+ | closed, not merged | reviewers: media permissions do not cover ISO and zip |
| [#29334](https://github.com/xbmc/xbmc/pull/29334) move user data to Documents | closed, not merged | reviewers wanted it opt-in; many TV remotes cannot reach the setting |
| [#27660](https://github.com/xbmc/xbmc/issues/27660) will not start after Android 11 to 14 upgrade | open | data directory unwritable; cause not established |
| [#26804](https://github.com/xbmc/xbmc/issues/26804) `xbmc_env.properties` denied | closed | the relocation file itself needs storage access |
| [#28479](https://github.com/xbmc/xbmc/issues/28479) any app can read Kodi's files through a provider | closed | fixed by [#29151](https://github.com/xbmc/xbmc/pull/29151) (merged, page); the check is in our checkout at `JNIXBMCFile.cpp:54` |

In rc2 the wall is `Splash.java.in:129-161` and `545-575`: Android 13+ (or 11+ on non-TV devices) needs all files access, older
versions need `WRITE_EXTERNAL_STORAGE`, and refusal ends in an error dialog whose only button is Exit. No upstream change removes it.
Fire OS 8 users have resorted to [adb commands](https://www.aftvnews.com/the-best-way-to-install-kodi-with-full-file-access-on-a-fire-os-8-device-like-the-2nd-gen-fire-tv-stick-4k-4k-max/).

### First launch and asset extraction

| Item | State | Point |
|---|---|---|
| [#28009](https://github.com/xbmc/xbmc/issues/28009) black screen at start | closed | Android trimmed the cache that held the assets |
| [#28129](https://github.com/xbmc/xbmc/pull/28129) keep assets in the data directory | merged (page) | fixes the above |
| [#28404](https://github.com/xbmc/xbmc/pull/28404) same problem | closed | duplicate of #28129 |
| [#29215](https://github.com/xbmc/xbmc/pull/29215) mark extraction complete only at the end | merged | adds the `.unpacked` stamp we see in rc2 |

These concern correctness. We found no upstream issue about extraction being slow. The cost is real: the rc2 arm64 APK has
4,850 asset entries, 71 MB unpacked, copied one at a time with a 4 KB buffer (`Splash.java.in:293`). A search for "first run" in
Android titles returned nothing.

### Sources and content by JSON-RPC

| Item | State | Point |
|---|---|---|
| [#5484](https://github.com/xbmc/xbmc/pull/5484) add source | opened 2014, closed, not merged | review asked for small changes; the author did not return |
| [#5071](https://github.com/xbmc/xbmc/pull/5071) headless work it came from | closed, not merged | |
| [#29066](https://github.com/xbmc/xbmc/pull/29066) `GetSources` for games | merged | still read only |
| [#20797](https://github.com/xbmc/xbmc/pull/20797) add movie without a scan | open (page) | reviewers question the use case |
| [#31011](https://github.com/xbmc/xbmc/pull/31011) JSON-RPC 15 | open draft for Kodi 23 (page) | breaks v14 clients and raises the add-on `xbmc.json` floor |

We did not find the pull request that added `SetSourceContent`. #31011 is a reason to keep every JSON-RPC call in `kodiport.py`.

`sources.xml` is loaded when settings load (`kodi:xbmc/settings/MediaSourceSettings.cpp:62-77`), so an external edit is not seen until
the profile reloads or Kodi restarts, and a later save by Kodi can overwrite it (inference). A small patch exposing
`CMediaSourceSettings::AddShare` would avoid the reload and revives an idea upstream reviewed without rejecting.

## 4. Alternatives not yet named

### A. Companion app that configures stock Kodi

**Through the data folder: no, on Android 11+.** Even with all files access, an app
["can't access the app-specific directories that belong to other apps"](https://developer.android.com/training/data-storage/manage-all-files).
[Forum users](https://forum.kodi.tv/printthread.php?tid=367858) report that some file managers get through on some devices, so it is not
something to build on. A companion with all files access could write `/sdcard/xbmc_env.properties` to move Kodi's data to shared storage
before first launch (`kodi:.../XBMCProperties.java.in:34`). Both apps would then need the permission.

**Through JSON-RPC: partly, and more than expected.** The common statement that JSON-RPC is off by default is true only for HTTP
(`services.webserver`, default false, `kodi:system/settings/settings.xml:2361`). The TCP server on port 9090 follows
`services.esenabled`, default **true** (`:2423`), and listens on loopback only because `services.esallinterfaces` is false (`:2467`).
It has no authentication and grants all permissions (`kodi:xbmc/network/TCPServer.cpp:556`, `NetworkServices.cpp:866`). So:

* an app on the **same device** should be able to connect to `127.0.0.1:9090`, change settings and bind content;
* an app on a **phone** cannot connect until the user enables remote control on the TV;
* neither can add a source or a stored password, and neither can pass Kodi's permission dialogs, which come before the server starts.

This follows from the source and has not been run on a device. The same fact is a risk for us: any app on the TV can control Kodi. If
our service calls JSON-RPC in-process, we could turn the TCP server off by default at the cost of some remote-control apps.

Verdict: useful for post-install help, unable to remove the worst first-run steps.

### B. Kodi embedded as a library in our own Android app

For: `libkodi.so` is already one shared library, and a native Android front end could draw its own first screen.
Against: it is a `NativeActivity` bound to Kodi's Java classes (`AndroidManifest.xml.in:100-122`), there is one instance per process, and
no supported embedding API was found. The whole app would be under Kodi's licence. Placing our own activity in front of Kodi's, as
`ARCHITECTURE.md` plans, gets most of the benefit.

### C. Kiosk or launcher

For: Kodi could start at boot and the home screen would be ours.
Against: a March 2026 report says a Google TV update
[stopped a third-party launcher from replacing the home screen](https://www.androidauthority.com/google-tv-update-blocks-projectivy-override-3649445)
for some users; whether that was deliberate is unclear. Real kiosk mode needs device-owner provisioning. It adds setup steps.
Suitable for managed hardware, not for a download.

### D. Thin media-server client

For: discovery plus Quick Connect and no scan is the shortest path of all, as JellyCon shows.
Against: it needs a server the user already runs. Better treated as an optional extra profile type later.

### E. Upstream first

For: an `addsource` method and an optional storage permission would help all Kodi users and shrink our patches.
Against: reviews take years (#5484, #20797) and storage changes have repeatedly been closed. Send patches, but do not wait for them.

### F. Unmodified Kodi plus an add-on from a repository

For: no fork, no rebranding.
Against: the user must first get through Kodi's dialogs, then enable unknown sources, find a zip and install it. This is the wizard route.

Conclusion: the planned rebranded build is the only option here that can remove the permission wall and, with the source patch above, add sources without a restart.

## Five patterns to copy

1. Put defaults in `appliance.xml`, not in a seeded `guisettings.xml`. Users keep their changes and "reset to default" works.
2. Keep the patch series small, numbered and pinned to a commit, and bundle add-ons through `addon-manifest.xml`, as LibreELEC does.
3. Skip any step whose answer is already known, as OSMC does for the network.
4. Secure the pairing page like Nuvio's Usenet server: random token in the QR code, header check, size limit, no secrets returned.
5. Recover on our own: a completion stamp written last, and a clean-profile fallback after repeated crashes that keeps the old profile.

## Five patterns to avoid

1. Wiping or overwriting a profile before the replacement has been verified.
2. Writing Kodi's databases or XML while Kodi runs, then forcing a restart. Use `SetSourceContent` and a source patch.
3. Asking technical questions during setup (path modes, hostname, SSH) instead of choosing a default.
4. Marking setup complete when a page is shown, or driving Kodi's dialogs with `SendClick`.
5. Unauthenticated LAN endpoints, fixed credentials, or a PIN that is broadcast.

## Limits of this research

* The GitHub API refused direct reads of `xbmc/xbmc` from this session. Its search endpoint gave titles and states; discussion came from
  the public pages. Closing dates and reasons are missing where the page did not show them.
* No behaviour above was tested on a device, and no wizard or fork was run.
* Team Kodi statements about "builds" were not found in a form we could cite; one candidate thread no longer exists.

## Clones read

`letv` LibreELEC/LibreELEC.tv bbfa578, `lesettings` LibreELEC/service.libreelec.settings 2dce34b, `coreelec` CoreELEC/CoreELEC c1b5217,
`osmc` osmc/osmc a1801f3, `spmc` koying/SPMC beca526, `mrmc` MrMC/mrmc 5a8e460, `openwizard` drinfernoo/plugin.program.openwizard
93db31c, `jfkodi` jellyfin/jellyfin-kodi e5d8c02, `jellycon` jellyfin/jellycon d2c2e70, `jfatv` jellyfin/jellyfin-androidtv 9383e8c,
`pkc` croneter/PlexKodiConnect aab8dbf, `nuviotv` tapframe/NuvioTV 3fddb18, `m3u` oxyroid/M3UAndroid 32f3658, `moonlight`
moonlight-stream/moonlight-android ac38957. NuvioTV, M3UAndroid and Moonlight are GPL-3.0: take ideas, and copy code only if the combined
work is distributed under GPL-3.0 terms.

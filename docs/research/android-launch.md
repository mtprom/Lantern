# Android launch path

What happens between pressing the icon and Kodi's first frame, what `distro/patches/01xx` change, and what was measured.
`Splash:N` is `tools/android/packaging/xbmc/src/Splash.java.in` line N in Kodi 22.0rc2 (commit d686683).

## Interactions before Kodi draws anything

Presses of OK or Back on the first start. Moving the focus is not counted.

| Android | Stock Kodi 22 | Presses | Patched | Presses |
|---|---|---|---|---|
| API 24 to 29, TV 30 to 32 | info dialog, storage prompt, microphone dialog, microphone prompt | 4 | none | 0 |
| TV 33 to 36, others 30 to 36 | info dialog, "all files access" page (toggle, back), microphone dialog, microphone prompt | 5 | none | 0 |
| API 37 | as above, then network dialog and network prompt | 7 | network prompt | 1 |

Stock, in order: `Splash:114` info dialog, `Splash:133` chooses between the settings page and the runtime prompt,
`Splash:590` and `Splash:630` go on to the microphone, `Splash:118` its dialog, `Splash:121` its prompt, `Splash:125` and
`Splash:128` the same for the network. Refusing storage ends at `Splash:158`, refusing the network at `Splash:612`, both with an
error dialog whose only button is Exit.

`android/robotests/PressCountTest.java` presses its way through both versions of Splash on Robolectric with the frameworks of API 24,
31, 34 and 37, as TV and as other device, and gets the numbers in the table. The other levels follow from the version checks in the
code. Nothing was counted on a device. There, the network prompt also depends on the system enforcing it for target 37.

Storage is not needed to start: the data folder is `getExternalFilesDir("")` (`xbmc/platform/android/activity/XBMCApp.cpp:1580`),
which needs no permission since API 19.

## The patches

| Patch | Change |
|---|---|
| 0100 | No storage or microphone at launch. On API 37 the system's network prompt alone, while unpacking runs behind it. Refusal continues. After two refusals it is not requested again. A dismissed prompt comes back at the next start. |
| 0101 | Asset installer, see below. Errors offer "Try again". |
| 0102 | Setup profiles from other apps and from adb, see below. |
| 0103 | The microphone is requested when the keyboard's microphone key is pressed. Listening starts by itself after consent. |
| 0104 | File access is requested when the user opens a folder on `/storage` in a file browser, the file manager or a media window, or a file from another app. Once per run. The view updates after consent. |
| 0105 | The data folder is `<external files>/.kodi` whatever `APP_NAME` is. Without this, renaming the app moves it to `.lantern` (`xbmc/settings/SettingsComponent.cpp:85`) and the inbox path in the architecture document would be wrong. |
| 0106 | `XBMCFileContentProvider` serves only `image://` to other apps. |
| 0107 | For the repack back end, which keeps the official `libkodi.so`: asks for the microphone from Java. |

The repack back end does not get 0103, 0104's trigger or 0105, since those live in native code. There, voice input needs a second
press after consent, the data folder is `.kodi` anyway, and nothing asks for file access, so local folders stay closed until the
user grants access in the system settings.

### Why 0106

The provider is exported without a permission. `openFile` gave any app every path that `CFileUtils::CheckFileAccessAllowed`
(`xbmc/utils/FileUtils.cpp:265`) lets through. That list blocks `passwords.xml` but allows the rest of `special://home`, which
includes the setup inbox and its passwords. `query` pastes the caller's string into a JSON-RPC request with `String.format`
(`XBMCJsonRPC.java.in:827`), so a crafted address can add fields to that request. This was found by reading; no exploit was
built. Stock Kodi has the same problem, so it is worth reporting upstream.

## Unpacking

Stock deletes the tree and unpacks it after every update, with one thread, a 4 KB buffer (`Splash:293`) and a canonical path
lookup per file (`Splash:322`). An older package with an older date is not noticed (`Splash:452` compares with `>=`), and a read
error deletes the package file (`Splash:362`).

The replacement is `AssetManifest`, `AssetPlan` and `AssetInstaller`, plain Java without Android classes:

* `.unpacked` lists checksum and size of every file and the identity of the package (size, date, update time, version). Any
  difference starts an update, in either direction.
* Unchanged files stay, with the `.pyc` files Python made from them. Everything the package does not hold is removed.
* Files about to change are struck off the manifest before the first is touched, and the identity is written last. So a killed
  process never leaves a file that passes for another. `survivesBeingKilled` kills real processes at random moments.
* Files are not flushed one by one. After the first reboot all checksums are verified once and damaged files replaced, which
  covers a power cut. A process that is killed on the very first start begins again.
* Space is checked before writing, and the message says how much is missing.

### Measurements

`android/bench/run.sh`, assets of `kodi-22.0-Piers_rc2-arm64-v8a.apk`: 4850 files, 71.5 MB unpacked, 33.8 MB packed. 7 rounds,
cases taking turns, on 4 shared cores with a load average of 13 from other work:

| Case | Wall median (min) | CPU median |
|---|---|---|
| First start, before | 596 (469) ms | 470 ms |
| First start, 1 thread | 557 (409) ms | 420 ms |
| First start, 2 threads | 460 (401) ms | 430 ms |
| First start, 3 threads | 417 (271) ms | 420 ms |
| First start, 4 threads | 438 (306) ms | 420 ms |
| Update from 21.3, before | 1119 (754) ms | 560 ms |
| Update from 21.3, 3 threads (3732 written, 1118 kept) | 699 (574) ms | 400 ms |
| New package with the same assets | 98 (85) ms | 70 ms |
| Check after the first reboot | 176 (105) ms | 120 ms |

System calls for one first start, from `strace -f -c`, which do not depend on the load (both include about 1700 `unlink` calls
from cleaning up, and starting the JVM):

| | Before | 3 threads |
|---|---|---|
| All | 204282 | 94887 |
| `readlink` (canonical paths) | 105951 | 56 |
| `write` | 20763 | 6146 |

What this does not show: this is OpenJDK on ext4 on a server disk with the package in the page cache. A TV box has slower cores,
ART instead of OpenJDK, eMMC flash and SELinux checks on every path lookup. The absolute times do not carry over, and the ratio
may not either. Threads give the least certain part of the gain: under load the CPU time saved is only about 10 percent. Splash
logs `Assets: N written, M kept, T ms`, so a device run gives the real number.

## Setup profiles from outside

| Way | Who can use it | File in the inbox | Add-on asks |
|---|---|---|---|
| `adb push profile.json <inbox>/` | adb shell | as pushed | no |
| `adb shell content write --uri content://app.lantern.tv.setup/profile < profile.json` | adb shell, root | `adb.json` | no |
| `lantern://setup?profile=<base64url>` | any app, any web page | `app.untrusted.json` | yes |
| `ACTION_VIEW` of a `content://` file | any app | `app.untrusted.json` | yes |
| `ACTION_SEND` with a stream or text | any app | `app.untrusted.json` | yes |

The inbox is `/sdcard/Android/data/app.lantern.tv/files/.kodi/userdata/addon_data/service.lantern.setup/inbox/`. Types are
`application/vnd.lantern.setup+json` and `application/json`. The second is needed because Android maps `.json` files to it, so a
file manager never sends the first. It also puts "Set up Lantern" in the share list for every JSON file.

An activity cannot tell who started it in a way that holds on all versions, so nothing that arrives there is trusted. The mark is
the file name, which only our code chooses, and it matches `inbox.py`. An envelope around the profile was built first and dropped:
the file name does the same with less. Only the last file of each kind is kept, the limit is 64 KB as in the add-on, reading stops
after 10 seconds, and there is no parameter for a network address, since any app could then make this one fetch it. `file://` and
our own content providers are refused, because they would be read with our permissions.

The adb route through `SetupProvider` exists because a provider learns the caller's uid from the system. Its manifest entry
requires `android.permission.DUMP`, and the code accepts only uid 0 and 2000, as `DUMP` can be granted to a debugging app.
It should also help where files pushed under `Android/data` belong to the shell user and the app cannot read them, which
is reported for Android 11 and later. Neither that problem nor the `content write` command was tried on a device here.

On API 29 and lower, an app with the storage permission can write into the inbox directly. It can equally replace Kodi's add-ons in
the same tree, so the inbox adds nothing to what such an app can do.

A link can end up in the browser history and in logs. Profiles with passwords should be sent as a file.

## Checks

`android/check.sh` applies all patches to a fresh copy, expands the templates, fails if one is missing from `Install.cmake`, builds
resources and manifest with `aapt2`, compiles all Java, lists calls newer than API 24 that are not in a reviewed list, compiles the
logic without Android on the class path, and runs the JVM tests.

`android/check.sh --activities` also runs `Splash` and `SetupActivity` on Robolectric 4.18.1 for API 24, 31, 34 and 37 (38 tests, all
pass): the first start, an update, a retry after a failed unpack, refusing the network prompt, and profiles arriving as link, file and
share. The first run downloads about 700 MB, pinned by hash in `android/robolectric.lock.json`. The stock figures come from the same
test compiled against unpatched sources and run with `-Dexpect=stock`; `check.sh` does not repeat that part. Robolectric does not run
the native library, the real permission dialogs or the vendor's settings pages.

The four changed C++ files passed `clang++ -fsyntax-only` for arm64 with the NDK, except for `xg::initJni` at `XBMCApp.cpp:191`, a
line the patches do not touch that needs Kodi's own crossguid build. They were not linked or run.

## Not done or not known

* No run on a device or emulator. The focus hand-over from Splash to Main while the network prompt closes deserves a look first.
* On TV with API 30 to 32 the runtime prompt opens media files only. Subtitles and `.nfo` files next to them stay invisible. Stock has
  the same limit; the settings page is missing on many of those devices.
* `MANAGE_EXTERNAL_STORAGE` is still declared. Google Play restricts it, so a store build may have to drop local sources.
* `xbmc_env.properties` on shared storage can still move Kodi's home folder, code included, once file access is granted.
* `CUtil::ResolveExecutablePath` (`xbmc/Util.cpp:1847`) builds `lib<app name>.so`, which patch 0001 makes wrong for a renamed app.

# Repack or source build

Measured on 2026-12-29 with Kodi 22.0rc2, 4 shared cores under heavy load. "Read" marks conclusions from the code, not from a device.

## Result

Both produce our own app with our own name, launcher, add-on and artwork. Repack is the better development loop and the only
way to get a test APK in seconds. Source is the better product: it is the only one that can change native code, remove Kodi's
name from everywhere, and come with source we can vouch for. Since both share the patches, overlay and packager, keeping repack for
development costs little.

| | Repack | Source |
|---|---|---|
| Build time | 3 s after an add-on change, 50 to 75 s after a Java change | dependencies took about 50 minutes on the shared machine; Kodi itself was still compiling when this was written |
| Download | 79 MB official APK, 26 Java libraries | NDK 720 MB, SDK, 66 tarballs (220 MB) so far |
| APK size, arm64-v8a | 73.6 MB (official 78.7 MB) | not measured yet |
| APK size, armeabi-v7a | 70.5 MB (official 75.5 MB) | not measured yet |
| ABIs | arm64-v8a, armeabi-v7a; x86 from a nightly that will be rotated away | those plus x86_64 (Kodi calls x86 unmaintained) |
| Java, manifest, resources | ours | ours |
| Native code (5 files in our series today) | cannot change | ours |
| Visible name | launcher and English strings ours; `GetAppName()` is still Kodi | ours |
| User agent | says Kodi | `Lantern/22.0 … Kodi_Fork_Lantern/1.0` (`SystemInfo.cpp:1313`) |
| libdvdcss | removed with `libdvdnav`, so no DVD folders or images | compiled out, DVD folders stay (`ENABLE_DVDCSS=OFF`, build not finished) |
| Update effort | new tag, hash and size in `distro.json`, rebase patches | the same, plus fixing the native build when it breaks |
| Reproducible | byte for byte, checked | the packaging is; `libkodi.so` not checked |

## What breaks when only the application id changes

libkodi.so holds `org.xbmc.kodi` as `CCompileInfo::GetPackage()`, and the class prefix `org/xbmc/kodi` derives from it. Changing the id in the
manifest and nothing else would do this:

1. **Crash at start (read).** `CXBMCApp`'s constructor loads `getPackageName() + ".XBMCBroadcastReceiver"` (`XBMCApp.cpp:174`) through
   `ClassLoader.loadClass` and creates an object from it (libandroidjni `BroadcastReceiver.cpp`). `app.lantern.tv.XBMCBroadcastReceiver` does
   not exist. Every other class name comes from `GetClass()` and still resolves.
2. **Not installable beside Kodi (read).** The provider authorities and the `DYNAMIC_RECEIVER_NOT_EXPORTED_PERMISSION` would still be Kodi's.
   Android refuses a second package that declares either.
3. **Wrong app launched at boot (read).** `XBMCBroadcastReceiver` starts the literal package `org.xbmc.kodi`.
4. **Search and TV channels use Kodi's authority (read)**: `content://org.xbmc.kodi.media/…` is a constant in the Java code.
5. **Video background (read).** `getIdentifier("VideoLayout", "id", getPackageName())` (`XBMCApp.cpp:1663`) finds nothing if the resource table keeps the
   old package name. The code tolerates that and leaves the colour unchanged.

Editing those strings in the official dex would mean disassembling it, because dex strings are sorted. Replacing the name inside libkodi.so is
not possible in place: `app.lantern.tv` is one byte longer.

## What the repack does instead

It drops the official dex, resources and manifest and compiles them again from the tag plus our patches:

* Java classes keep the package `org.xbmc.kodi`, which native code needs. In the templates, `@APP_PACKAGE@` becomes the class package in code
  and our id inside string literals.
* A one line subclass `app.lantern.tv.XBMCBroadcastReceiver` satisfies point 1. The native method is registered on its parent.
* Resources, authorities, permission and label use our id, which settles points 2 to 5.

The result passes all 34 checks of `lantern verify`. The official APK fails 16 of them, as it should. An x86 repack installed on the
Android 12 TV emulator (`pm install`: Success). **No repacked APK has been seen starting yet**, on an emulator or a device.

Still wrong in any repack, because it is native:

* Opening a file under `/storage/` in another app asks for the authority `org.xbmc.kodi.fileprovider` (`XBMCApp.cpp:1051`), which we do not
  declare. Expect that action to fail (read).
* Our app lists itself among the Android apps, since the filter compares with `org.xbmc.kodi` (`AndroidAppDirectory.cpp:48`).
* "Kodi" remains in the user agent, the log, the system information page and wherever `CSysInfo::GetAppName()` is shown.
* The native halves of our patches are missing, so Java must cope without them.

## A trap in the source build

Upstream derives the library name from `APP_NAME` (`Macros.cmake:815`). Renaming the app in `version.txt` after `tools/depends` has been built
gives `liblantern.so`, while 45 Python modules (Pillow and pycryptodome) are linked to `libkodi.so` and cannot be loaded. Renaming it before
moves the add-on headers to `include/lantern`, where add-ons that include `<kodi/…>` do not look. The bundle step also copies
`share/lantern`, while Pillow is in `share/kodi`.

The build in `/path/to/build` shows the second effect: `chain-arm64.log:1438` has "Could not find a package configuration file provided by
"Kodi"", so `peripheral.joystick` was not built. `make` reports success all the same; only `cmake/addons/.failure` names the add-on. `lantern
source` checks that file. The missing `libkodi.so` was seen in a staged tree made for the purpose, not yet in a real build.

Patch 0001 keeps the internal name `kodi` and leaves the visible name free.
`lantern verify` reports the problem as "bundled library dependencies resolve".

Two more findings from that build:

* Kodi's CMake step ignores the `KODI_MIRROR` environment variable and downloads from mirrors.kodi.tv, which this sandbox refuses. It needs
  `-DKODI_MIRROR=…`, passed in `CMAKE_EXTRA_ARGUMENTS`.
* Binary add-ons come from the tip of a branch. We pin `peripheral.joystick` to the commit of 22.0.12, the version in the official APK.

A tree configured without the patch can be repaired: apply 0001, run the `cmakebuildsys` step again and rebuild. Its objects should mostly come
from ccache (not tried).

## Licence and trademark exposure

`../RELEASING.md` has the details. The differences between the two routes:

* A repack is a modified version under Kodi's trademark policy, which asks unapproved ones to carry no Kodi marks. The repack cannot fully
  comply, because of `GetAppName()`.
* Whoever hands out an APK owes the complete source of that binary. For a repack that includes Team Kodi's native build, whose exact inputs
  we did not see. For a source build, `lantern source-bundle` packs them.

So: do not give repacked APKs to anyone outside the team.

## Not verified

* Starting, playing and updating any of these APKs on real hardware.
* A finished source build through `lantern source`. The steps match the build that is running, and packaging was tested on a staged tree
  made from the official APK's files.
* Add-ons that need the removed Python parts (`tkinter`, `idlelib`, `turtle`, `venv`, `ensurepip`, `pydoc_data`).
* `setuptools` (8 MB, 820 files) and Kodi's web interface (9.7 MB) are candidates to drop next. We kept them because older add-ons import
  `distutils` through the first, and the web server setting points at the second.

# Building

One tool, `tools/lantern` (Python 3.11 or newer, standard library only), drives both back ends. Names, versions and hashes come from
`distro/distro.json`.

```
tools/lantern repack --abi arm64-v8a            # official APK + our layer
tools/lantern source --abi arm64-v8a --work /w  # compile Kodi, then the same packaging
tools/lantern verify out/lantern-arm64-v8a-repack.apk
tools/lantern package --stage arm64-v8a=DIR --stage armeabi-v7a=DIR   # one APK for both, out/lantern.apk
```

## What you need

| | repack | source |
|---|---|---|
| Host | JDK 17 or newer, git | also a C/C++ toolchain, see `ci/Dockerfile` |
| Android SDK (`ANDROID_HOME`) | build-tools 37.0.0, platform android-37.0 | also NDK 28.2.13676358 |
| Disk | 1 GB | at least 10 GB per ABI (7.6 GB after the dependencies, Kodi still compiling) |

`ci/Dockerfile` has both as image targets, with the base image, the dated Ubuntu snapshot and all Android archives pinned:

```
docker build --target repack -t lantern-repack ci
docker run --rm -v "$PWD:/repo:ro" -v ~/lantern-cache:/cache -v "$PWD/out:/out" \
  lantern-repack repack --abi arm64-v8a --out /out/lantern.apk
```

The `repack` target was built and used here. The `source` target was not built (it needs a 720 MB NDK download and the machine was
compiling); its package list mirrors the machine on which the source build runs.

## Commands

* `fetch` downloads the official APKs. A file is used only if its SHA-256 matches, whichever mirror served it.
* `repack` builds from the official APK. `source` builds everything. `--profile file.json` bakes in a provisioning profile, checked with
  the add-on's own parser. Anyone who has the APK can read a baked password; `verify` fails on one unless told otherwise.
* `source` runs bootstrap, configure, depends, binary-addons, cmake, compile and stage. Finished steps are skipped on a rerun, `--until`
  stops early, `--dry-run` prints the commands, and logs are in `<work>/<abi>/stamps/`. Changing a native patch needs a new work
  directory. Changing Java, resources, add-ons or artwork only repeats the packaging.
* `package --stage ABI=DIR` packages a native build made by hand. DIR is `tools/android/packaging/xbmc` in the CMake build directory after
  `make stage`. It also works after a `make apk` that failed at Gradle, which is that target's last step. Repeat `--stage` to put several
  ABIs in one APK. `--hide-path DIR` replaces the build directory, which compilers write into their output, by a neutral path of the same
  length. `source` does that by itself for a work directory at least two folders deep.
* `overlay --into DIR` lays our add-ons, artwork and defaults over an unpacked asset directory.
* `verify` inspects any APK from the outside, 40 checks. It tells the release key, throwaway debug keys and unknown keys apart; `--release` accepts
  only the release key, whose certificate hash is in `distro/release/signing-certificate.sha256`.
* `art` redraws `distro/branding` after a change of name. `deps` resolves the Java libraries again and rewrites the lock file.
* `source-bundle --tarballs DIR --build <work>/<abi> --out FILE.tar.gz` packs the complete source, which the GPL obliges us to offer with an
  APK. See `RELEASING.md`.
* `notices` collects the licence texts of the bundled libraries again. Run it after a dependency changes.

## How packaging works

Both back ends end in `tools/lanternlib/package.py`: Kodi's libraries and assets, plus an Android layer compiled with aapt2, javac and d8
from the pinned tag and the patch series, plus the overlay. Gradle is not used. Kodi's `make apk` runs the Gradle wrapper, which
downloads Gradle, its Android plugin and their dependencies without pinned checksums (and was refused by the network policy of the build machine).
The 26 Java libraries are pinned by hash in `distro/java-deps.lock.json`.

The overlay changes these things in Kodi's assets:

* adds `addons/*` and lists them in `system/addon-manifest.xml`, so Kodi enables them at first start;
* replaces Kodi's artwork, and its name in the English interface strings. Kodi ignores a translation whose English text differs, so
  other language packs fall back to our English for those strings;
* leaves out what `remove_addons` and `remove_assets` list: the version check, Kodi's donation page image, and Python parts that cannot
  run on Android or are tests. That is 531 fewer files to unpack on first start (4850 to 4319 before our add-on);
* adds the licence texts and notices as `licenses/*`;
* rewrites the header of each `.pyc`. The official files are tied to source timestamps, which change when the app unpacks its assets, so
  all 760 are stale on every device. The rewritten kind (PEP 552, unchecked hash) stays valid.

`system/settings/appliance.xml` holds product defaults. They are defaults, not locks.

## Signing

Without configuration a 2048 bit throwaway key is generated in `~/.cache/lantern` (mode 0600) and never leaves it. For a release, set
`LANTERN_KEYSTORE` (a PKCS12 file outside the repository) and `LANTERN_KEYSTORE_PASSWORD_FILE` or `LANTERN_KEYSTORE_PASSWORD`. `LANTERN_KEY_ALIAS`
defaults to `release`. An update installs only over an APK signed with the same key, so
keep release keys safe. The version code is Kodi's times 100 plus `app.revision`.

## Reproducibility

`SOURCE_DATE_EPOCH` defaults to the commit time of the Kodi tag. Zip entries are sorted with a fixed date, compressed libraries are copied
from the official APK byte for byte, and RSA signatures are deterministic.

Checked on 2026-12-29 with one key:

| Comparison | Result |
|---|---|
| armeabi-v7a repack twice: other directory, time zone, locale, umask and an empty build cache | identical, SHA-256 `110c10cf…` |
| arm64-v8a repack on the host (Python 3.13) and in the container (Python 3.12, no network) | identical, SHA-256 `75e16b75…` |

A different key gives a different APK. Assets from a source build go through the host's zlib, so distributions that ship zlib-ng may
compress them differently. Whether two *source* builds give the same `libkodi.so` has not been tested.

## CI

`ci/build.yml` is a GitHub Actions workflow. It runs only once copied to `/.github/workflows/`, and it has not run yet. Every push runs
the unit tests and a double repack with a byte comparison. Source builds for arm64-v8a, armeabi-v7a and x86_64 start by hand, in two jobs
that hand over a cached work directory, because hosted runners stop after six hours.

## Environment variables

| Variable | Use |
|---|---|
| `LANTERN_CACHE` | cache directory, default `~/.cache/lantern` |
| `LANTERN_OUT` | default output directory, default `out` |
| `LANTERN_APK_DIR` | directory with already downloaded official APKs (hashes are still checked) |
| `LANTERN_KODI_GIT` | local Kodi clone with the tag (the commit is still checked) |

## Tests

`python3 -m pytest tools/tests` needs no SDK and no network.

## Rebuilding the 0.2 asset update

The Android and native code for 0.2 is unchanged from Lantern 0.1.0. The following commands use the two original [0.1.0 release files](https://github.com/mtprom/lantern/releases/tag/v0.1.0) saved in a separate directory. Both tools check their base file against its pinned SHA-256. Run from a clean checkout using Python 3.11+, JDK 17+ and Android SDK Build Tools 37.0.0 under ANDROID_HOME.

```sh
mkdir -p out
python3 tools/refresh_apk.py /path/to/0.1.0/lantern.apk out/lantern.apk
python3 tools/refresh_source.py /path/to/0.1.0/lantern-source.tar.gz out/lantern-source.tar.gz
(cd out && shasum -a 256 lantern.apk lantern-source.tar.gz > SHA256SUMS)
```

The first command makes a **test build** by default. For a release set LANTERN_KEYSTORE and LANTERN_KEYSTORE_PASSWORD_FILE to private files outside the repository, then add `--release` to the first command and use a new output directory. This requires the original signing certificate and passes the result through release verification. Regenerate the checksums after signing. Neither tool overwrites a previous output.

The build retrieves missing add-on sources over HTTPS into LANTERN_CACHE/addons, verifies the exact hashes in `distro/addons/lock.json`, and embeds the modified add-ons in the APK. The complete source archive includes the original ZIPs under `lantern/distro/addons/` for offline builds. Do not upload build caches or signer files. The original ZIPs include upstream API client keys. Review their use before distribution.

Use the full native build above for Android, Kodi, patch or native dependency changes. The source refresh checks the inputs against the 0.1.0 archive and fails if native inputs have changed.

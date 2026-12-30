# Releasing

## Open before a public release

| Point | State |
| --- | --- |
| Name "Lantern" | Not cleared. It is a common word and no trademark search was made. A change of name later also changes the app id, so people would have to install again |
| Kodi's trademarks | A modified version must not use Kodi's name or logo as its own. The app and the artwork are renamed, and "Powered by Kodi" with a disclaimer is in the app, `README.md` and `NOTICE`. Read Kodi's [trademark policy](https://kodi.wiki/view/Official:Trademark_Policy) before each release |
| Source offer | The GPL requires the complete source next to the app. Attach `lantern-source.tar.gz` to the same release and keep it as long as the APKs |
| Codec patents | The app has software decoders for HEVC, H.264 and others. The GPL gives no rights to other people's patents. No lawyer has looked at this |
| API keys of the scrapers | TMDB, fanart.tv and Trakt keys belong to Team Kodi. Kodi's repository publishes them but gives no permission to others. TMDB's terms could not be read during preparation. Get an own TMDB key and put it in `tmdb_api_key` in `distro/distro.json`; the other two have no setting yet. Team Kodi's keys can be blocked at any time, and lookups would stop |
| Physical devices | Never tested on one. Do run 1 of `DEVICE_TEST_PLAN.md` on a 32-bit Fire TV stick and a 64-bit device first |
| Kodi 22 | Based on a release candidate, not on the final version |
| Android developer verification | From 2027 certified Android devices may refuse apps of unregistered developers. Registration needs the owner's identity |

## File names

The names never change, so `https://github.com/mtprom/lantern/releases/latest/download/NAME` always gives the newest one. GitHub redirects this address
and Downloader follows it. It works only if the repository is public and the release is not marked as a pre-release or draft.

| Name | Content |
| --- | --- |
| `lantern-tv.apk` | arm64-v8a and armeabi-v7a, about 115 MB. The default |
| `lantern-tv-arm64.apk` | arm64-v8a, about 75 MB |
| `lantern-tv-arm32.apk` | armeabi-v7a, about 72 MB |
| `lantern-source.tar.gz` | complete source |
| `SHA256SUMS` | hashes of the files above |

Android installs the libraries of one ABI from the combined file, the 64-bit ones where the system has them. The rest of the
content is shared by both. All Python modules with native code are in `lib/<abi>/`. The packager stops if any other file differs
between the two builds, except build records of Python and the list of platforms in a native add-on, which it joins.

## Signing key

The release key is a PKCS12 file that never enters a repository. Everyone who has it and its password can publish updates that installed apps
accept. Without it no update can be installed over an existing app. Keep two copies offline, and keep the password apart from the file.

`distro/release/signing-certificate.sha256` holds the public certificate's hash. `tools/lantern verify --release` accepts only that key.

## Steps

1. Raise `app.revision` in `distro/distro.json`. Commit everything; the source bundle and the export refuse uncommitted files.
2. Compile both ABIs with `tools/lantern source`, or use finished builds. WORK is the build directory.
3. Set `LANTERN_KEYSTORE` and `LANTERN_KEYSTORE_PASSWORD_FILE`. Make sure `LANTERN_TEST_JSONRPC` is not set. Then package:

   ```
   A=arm64-v8a=WORK/arm64-v8a/kodi/tools/android/packaging/xbmc
   B=armeabi-v7a=WORK/armeabi-v7a/kodi/tools/android/packaging/xbmc
   tools/lantern package --stage $A --stage $B --hide-path WORK --out out/lantern-tv.apk
   tools/lantern package --stage $A --hide-path WORK --out out/lantern-tv-arm64.apk
   tools/lantern package --stage $B --hide-path WORK --out out/lantern-tv-arm32.apk
   ```

4. Pack the source of the same commit:

   ```
   tools/lantern source-bundle --tarballs WORK/tarballs --build WORK/arm64-v8a --out out/lantern-source.tar.gz
   ```

5. Check each APK: `tools/lantern verify --release FILE`.
6. Export the public files into an empty folder: `tools/export_release.py FOLDER`.
7. Scan everything that will be public. `--word` takes names and hosts that must not appear:

   ```
   tools/privacy_scan.py FOLDER out/*.apk out/lantern-source.tar.gz --word NAME
   ```

8. Install `lantern-tv.apk` on a device with 32-bit and one with 64-bit Android, over the previous release too.
9. `cd out && sha256sum *.apk *.tar.gz > SHA256SUMS`
10. Commit the exported files in the public repository, tag that commit, and make the release with `distro/release/NOTES.md` as its text.
11. Download `lantern-tv.apk` through the address above on a TV, and compare its hash.

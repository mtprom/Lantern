# Testing

```
tests/run.sh unit                      # plain pytest, no Kodi, seconds
tests/run.sh integration               # real Kodi 22, 7 to 10 minutes with 2 shards
LANTERN_SHARDS=3 tests/run.sh integration -k phone
```

`run.sh` always adds the whole suite folder, so choose tests with `-k`, not with a file name.

The integration tests support one Kodi: our patched 22, built for Linux. Kodi 20.5 from Ubuntu is no longer supported.

## What the integration tests need

* Root, or a container where the user is root: each test builds a private network with `ip`, `unshare` and `nsenter`.
* Ubuntu packages: `xvfb xdotool imagemagick ffmpeg openssl samba nfs-ganesha nfs-ganesha-vfs rpcbind iproute2 zbar-tools gdb`.
  Installing them may enable system services. The tests never use those services or their configuration.
* `pip install -r tests/requirements.txt`, and a Chromium for Playwright.

If the Kodi build, Xvfb, xdotool, ffmpeg or root is missing, every integration test is skipped. If Samba, Ganesha or Playwright is missing,
only the tests that need it are skipped. Read the skip count before trusting a green run.

## The Kodi build

```
export LANTERN_KODI_BINARY=/path/to/build/kodi-x11    # the binary
export LANTERN_KODI_ROOT=/path/to/build               # folder with addons, media, system and userdata
tests/run.sh integration
```

`LANTERN_KODI_ROOT` may be left out if it is the binary's folder. Without `LANTERN_KODI_BINARY` every integration test is skipped. Nothing is written to
the build folder.

## How it works

* **Asset root** (`harness/kodi.py`). A tree of symlinks to the build folder, selected with `KODI_HOME`. `distro/overlay` and
  the add-on are copied over it and the add-on is listed in `system/addon-manifest.xml`, as in the distribution. Our
  scrapers are made with the same code as in the build (`tools/lanternlib/scrapers.py`).
* **Kodi.** Own `HOME`, own Xvfb, JSON-RPC on port 8080 of its own address, debug log on. Settings come from
  `advancedsettings.xml`, so Kodi still sees a first start.
* **Network** (`harness/lan.py`). A switch in a network namespace. Kodi is at `198.18.N.50`, servers at `.10` and up, the phone
  on the host at `.1`. Forwarding is off, so discovery cannot reach the real network. Name lookups fail at once.
* **Servers.** HTTP listing and WebDAV with basic auth (Python), Samba on port 445 with a private configuration, NFSv3 with its
  own portmapper. The media is 60 second ffmpeg test patterns with NFO files, built once in `/tmp`.
* **Plain names.** `test_plain_names.py` uses films and episodes without NFO files, over HTTP and SMB.
* **Film database** (`harness/tmdb.py`). A local server answers as `api.themoviedb.org` with a certificate of a test authority. The name comes from
  a hosts file in the TV's namespace, and `SSL_CERT_FILE` makes Python trust the authority. The product is unchanged and still verifies TLS.
* **Phone** (`harness/phone.py`). Headless Chromium with a Pixel 7 profile uses the add-on's page through its visible labels. The
  link comes from decoding the QR code in a screenshot of the TV.
* **Remote.** `kodi.press()` sends X key events and counts them. `react()` first waits a second, because the setup screen
  ignores keys for 0.6 s after it moves the focus.

After every test the harness also fails if the test password, plain or encoded, is in any Kodi log, if Python raised an exception
inside Kodi, or if Kodi dumped core. A failed test leaves a screenshot, the log, `sources.xml` and `state.json` in
`tests/integration/.artifacts/<test>/`. They can contain pairing codes and test logins; the folder is not committed.

The run ends with a table of key presses and restarts for each path from first start to playing video. On 2026-12-30 (64 tests, all passed):

| Path | Presses | Restarts |
| --- | --- | --- |
| Profile with autoplay | 0 | 0 |
| Phone with QR code, with "Start playing when it is ready" ticked | 0 | 0 |
| Phone with QR code, SMB with a login | 1 | 0 |
| Profile in the inbox: HTTP, NFS, SMB or WebDAV | 1 | 0 |
| Built-in profile, SMB with a login | 1 | 0 |
| Open share found on the network | 2 | 0 |
| File from another app | 3 | 0 |
| Inbox profile, then by way of the home screen | 4 | 0 |

A Kodi without patch 0200 still needs a restart for a new login. Only unit tests cover that path now.

## Known crashes and hangs of Kodi itself

* **Quit deadlock, Kodi 22.** If a weather job ends while Kodi quits, Kodi never exits (see `research/metadata.md`). `test_login_works_without_a_restart` hits
  it often. After 20 seconds the harness takes the stack with gdb. Only if both sides of this deadlock are in it does the harness kill Kodi, print a pytest warning
  and go on. Patch 0202 removes this wait. With it the full run of 50 tests on 2026-12-29 had no such warning. Any other hang fails the test. Tests that measure how long quitting takes still fail.
* A crash before the add-on's first log line is retried once and reported as a pytest warning; Kodi 20.5 had one in libudev. Any other crash fails the
  test with its stack.
* Kodi 20.5 crashed if it exited within half a second of a change to a skin setting. The service still waits a second before an unattended restart.
* Kodi cannot quit while a job is waiting for the network. With an NFS source on an address that never answers, quitting stock Kodi 20.5 took 162 s in
  `mount_getexports_timeout`.

## Android emulator

The compiled app (x86, test build with JSON-RPC open) on Android TV 12 in software emulation, 2026-12-29. Scripts are in `tests/android/`.

| Check | Result |
| --- | --- |
| Clean install and first start | no prompts, no presses, setup opens by itself |
| Phone pairing with a WebDAV folder that needs a login | 1 press on the remote, no restart, 3 of 3 films in the library, video plays |
| Home screen: the Remove button, long press on a card, Up and Down between the rows (2026-12-30, `home_and_live_tv.py`) | works, the films stay in the library |
| Live TV from a test provider: playlist, groups, a live HLS channel (2026-12-30) | plays. Neither the playlist nor the stream address is in the log |
| Test password in the log | not found |
| Install a newer build over it | library kept, straight to Home |
| Home button, then open the app again | same process, 3 s |
| Clear data, then stop the app 3, 6 and 12 s into its first start | the next start unpacks and reaches setup |
| "Getting ready" page | setup replaces it directly, 2 min 38 s after it appeared on this emulator |

The stops are timed from outside. Whether one of them hit the middle of the unpacking is not visible on a production system image; the
JVM tests cover an interrupted unpack. Stock Kodi needed 32 presses from launch to playback on the same emulator.

`android/check.sh --activities` compiles the patched Java and runs 29 JVM and 38 Robolectric tests, for API 24, 31, 34 and 37.

## Not covered

A physical Android device, Android 13 or later beyond Robolectric, the real TMDB, real remotes, audio output, hardware decoding, and frame rate. Rendering is in software without a
sound device, so timing here says little about a TV.

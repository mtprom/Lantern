# Kodi internals for provisioning

Source: Kodi 22.0rc2, commit `d686683a55d5`, read at `/path/to/kodi`. All paths are relative to that tree. Everything
here was read from source; nothing was run on a device or against a running Kodi. The only code executed was a type check and
SWIG run of the patch in the appendix. Points that need a runtime check are listed at the end.

## Summary

* Kodi 22 already has `VideoLibrary.SetSourceContent`, a JSON-RPC method that does what the "Set content" dialog does. No SQLite
  access and no patch is needed to assign content.
* Nothing in stock Kodi lets an add-on add a source or a persistent credential to the running process. `sources.xml` is read when
  settings load, and `passwords.xml` is read once on first use. This is the one gap worth a native patch.
* A video library does not need `sources.xml` to be loaded. Content assignment plus scan fills Home in the same session. Only the
  Files view, and browsing the source through JSON-RPC, wait for a restart.
* The recommended patch is one Python binding, `xbmcvfs.addSource()`, about 125 lines in two files. A Python binding is better than a
  JSON-RPC method here because the password never passes through the JSON-RPC log or a network-reachable interface.
* `start="startup"` and `start="login"` no longer mean anything in 22. Services start after the first window is activated.
  A one-line change to Estuary's `Startup.xml` lets setup appear before Home.

## 1. Media sources at runtime

### Loading and saving

`CMediaSourceSettings` is a settings handler (`xbmc/settings/Settings.cpp:540`). `OnSettingsLoaded()` calls `Load()`, which clears
the six in-memory lists and parses `sources.xml` (`xbmc/settings/MediaSourceSettings.cpp:62-109`). A search for callers finds no
other reader in the application. Loading therefore happens at process start and when a different profile's settings are loaded.

`Save()` writes the in-memory lists over the whole file (`MediaSourceSettings.cpp:116-139`). It runs when a user adds, edits, locks
or deletes a source. So an add-on that edits `sources.xml` while Kodi runs has two problems: the change is invisible, and the next
native save silently discards it.

The lists are plain vectors with no lock (`xbmc/settings/MediaSourceSettings.h`, private members). Any native change must run on the
application thread.

### What an add-on can try without a patch

| Route | Result |
|---|---|
| Write `sources.xml` | Seen at next process start. Lost if Kodi saves sources first |
| `UpdateLibrary(video)`, `VideoLibrary.Scan` | Scans paths from the database. Does not read `sources.xml` |
| `Files.GetSources` | Read only. There is no add method (`xbmc/interfaces/json-rpc/JSONServiceDescription.cpp:98-104`) |
| `ReloadSources` builtin | Does not exist |
| `LoadProfile(Master user)` | No reload: the master-to-master path returns early (`xbmc/profiles/ProfileManager.cpp:288-298`) and stops services, including ours (`:266`) |
| Switch to another profile and back | Does reload, but kills the calling service and rebuilds the GUI. Not suitable |
| `RestartApp` | On Android it only finishes the activity. See below |

`RestartApp` reaches `Stop(EXITCODE_RESTARTAPP)` because Android builds define `TARGET_LINUX`
(`cmake/scripts/android/ArchSetup.cmake:5`, `xbmc/application/ApplicationMessageHandling.cpp:154-158`). `CXBMCApp::Stop` then calls
`ANativeActivity_finish` (`xbmc/platform/android/activity/XBMCApp.cpp:496-512`) and nothing starts the app again.
`RestartActivity` only handles a launch the user makes during shutdown (`tools/android/packaging/xbmc/src/Main.java.in:336-343`).
The user would land on the TV launcher.

One other route needs no patch: the Java launcher can write `sources.xml` and `passwords.xml` before it starts `Main`, because
the native side has not read them yet. That suits baked-in profiles and profiles delivered by intent on a cold start. It cannot
serve phone pairing, which happens while Kodi runs.

### A library works without a loaded source

* `CVideoDatabase::GetPaths` builds the scan list from the `path` table only (`xbmc/video/VideoDatabase.cpp:221-298`).
* The scanner checks `CDirectory::Exists()`, not the source list (`xbmc/video/VideoInfoScanner.cpp:239`).
* Listing checks `IsDatabasePathUnlocked`, which returns true when no master lock is set (`xbmc/GUIPassword.cpp:588-595`).
* When a scan ends, `ResetLibraryBools()` makes `Library.HasContent(...)` re-evaluate, so Home changes by itself
  (`VideoInfoScanner.cpp:303`).

Two things do depend on the loaded list. `sources://video/` reads it (`xbmc/filesystem/SourcesDirectory.cpp:41-44`), and so does
`RemoteAccessAllowed` (`xbmc/utils/FileUtils.cpp:149-158`), which guards `Files.GetDirectory` even for add-ons
(`xbmc/interfaces/json-rpc/FileOperations.cpp:86`). Probe a new path with `xbmcvfs`, not JSON-RPC.

### What a patch should call

The "Add source" dialog is the reference (`xbmc/dialogs/GUIDialogMediaSource.cpp:127-152` and `:610-633`):

1. `CPasswordManager::SaveAuthenticatedURL(url)` with credentials, then clear domain, user and password from the URL.
2. `CMediaSource::FromNameAndPaths(name, {path})`.
3. `CMediaSourceSettings::AddShare(type, share)`, which appends and calls `Save()` (`MediaSourceSettings.cpp:266-301`).
4. The dialog then opens "Set content". A silent version skips that and calls `VideoLibrary.SetSourceContent`.

Send `GUI_MSG_UPDATE_SOURCES` afterwards so an open source list refreshes (`xbmc/windows/GUIMediaWindow.cpp:342-358`). Use
`TMSG_CALLBACK` with `SendMsg` to run steps 1 to 3 on the application thread
(`xbmc/messaging/ApplicationMessenger.cpp:229-237`).

## 2. Content type and scraper

### The native method

`VideoLibrary.SetSourceContent` (`xbmc/interfaces/json-rpc/VideoLibrary.cpp:1015-1088`, schema `schema/methods.json:5291`,
permission `UpdateData`) finds the enabled scraper, calls `CVideoDatabase::SetScraperForPath`, clears the directory cache, and
starts a scan if `refresh` is true.

```json
{"jsonrpc":"2.0","id":1,"method":"VideoLibrary.SetSourceContent","params":{
  "path":"smb://nas/movies/","content":"movies","scraperid":"metadata.themoviedb.org.python",
  "scanrecursive":true,"usedirectorynames":false,"refresh":true}}
```

Return values worth handling: `NotFound` (-32098) if the scraper is missing or disabled, `InvalidParams` (-32602) if it does not
serve that content type. A successful reply does not prove the row was written, because `SetScraperForPath` returns void and
swallows database errors (`VideoDatabase.cpp:6370-6427`).

With several sources, set `refresh` on each. The method queues scan jobs. `VideoLibrary.Scan` is different: calling it while a scan
runs stops that scan (`xbmc/interfaces/builtins/LibraryBuiltins.cpp:317-324`).

Content `music` is not accepted here. Music sources have no scraper binding; add the source and call `AudioLibrary.Scan` with the
directory. `UpdateSources()` in the music scanner copies sources from the in-memory list
(`xbmc/music/infoscanner/MusicInfoScanner.cpp:311`), so per-source filtering also needs the source to be loaded. The profile's
`mixed` content has no equivalent in Kodi: a path has one content type. Treat it as a source without content.

### What is written

`path` columns (`xbmc/video/VideoDatabaseDDL.cpp:97-101`): `idPath, strPath, strContent, strScraper, strHash, scanRecursive,
useFolderNames, strSettings, noUpdate, exclude, allAudio, dateAdded, idParentPath`.

| Case | strContent | scanRecursive | useFolderNames |
|---|---|---|---|
| Movies, file names, recursive | `movies` | 2147483647 | 0 |
| Movies, file names, not recursive | `movies` | 0 | 0 |
| Movies, one folder each, recursive | `movies` | 2147483647 | 1 |
| Movies, one folder each, not recursive | `movies` | 1 | 1 |
| Path holds a single movie | `movies` | 0 | 1 |
| TV library | `tvshows` | 0 | 0 |
| Path holds a single show | `tvshows` | 0 | 1 |
| Music videos | `musicvideos` | as movies | as movies |

The mapping is in `VideoLibrarySetSourceContent.cpp:87-116` and matches `CGUIDialogContentSettings::Show`. `strSettings` holds the
scraper's settings as XML from `CScraper::GetPathSettings()`; pass an empty string to get the scraper's defaults. Default scrapers
are `metadata.themoviedb.org.python`, `metadata.tvshows.themoviedb.org.python` and `metadata.local` for music videos
(`system/settings/settings.xml:1795-1811`).

### Database version and direct writes

The schema version is 150 (`xbmc/video/VideoDatabaseMigration.cpp:1505-1508`), so the file is `MyVideos150.db`. At startup Kodi
copies the newest older version and migrates it. A version bump is a routine event between releases.

Do not write SQLite directly:

* The file name and columns are tied to the version.
* Kodi's busy handler sleeps 100 ms and always retries (`xbmc/dbwrappers/sqlitedataset.cpp:205-209`). If an add-on holds a write
  lock, a Kodi thread that needs the database waits without limit. On the GUI thread that is a frozen screen.
* `AddPath` also sets `idParentPath` and handles archive aliases (`VideoDatabase.cpp:495-546`), which direct SQL would skip.
* The video directory cache is not cleared.

## 3. Credentials

### Format and lookup

```xml
<passwords>
  <path>
    <from pathversion="1">smb://nas/movies</from>
    <to pathversion="1">smb://user:pass@nas/movies/</to>
  </path>
</passwords>
```

The file is in the profile directory. Values in `to` are URL encoded, and a Windows domain is written `DOMAIN;user:pass@`. Passwords
are stored as plain text, which is Kodi's normal behaviour.

`from` is `protocol://host/share` with no port and no trailing slash (`xbmc/PasswordManager.cpp:213-219`). For HTTP and WebDAV
"share" is the first path segment. Every entry is also registered for the whole host (`:116-118`, `:170-172`). Consequences:

* Two services on one host with different ports share credentials. Kodi's own test fixes this as intended behaviour
  (`xbmc/test/TestPasswordManager.cpp`, `LookupIgnoresThePort`).
* `dav` and `davs`, or `http` and `https`, are separate keys.
* With two accounts on one host, the last one saved wins for shares that have no entry of their own.

### Load timing

`Load()` runs on the first lookup only (`PasswordManager.cpp:36-41`). HTTP requests also trigger lookups
(`xbmc/filesystem/CurlFile.cpp:2038`), so the file has usually been read soon after start. Editing it later has no effect, and a
later `Save()` overwrites it from memory. `Clear()` forces a reload but is only called on a real profile switch
(`xbmc/profiles/ProfileManager.cpp:364`).

### Flow by protocol

| Scheme | Credential use |
|---|---|
| smb | `CDirectory` and `CFile` call `URIUtils::AddCredentials`; SMB also looks up itself (`SMBDirectory.cpp:242`, `SMBFile.cpp:1564-1569`) |
| dav, davs, http, https | `AddCredentials` in `Directory.cpp:194`, `File.cpp:330`, `CurlFile.cpp:2038` |
| nfs | Accepted by the password manager, but `NFSFile.cpp` never uses a user or password. Access is by export rules |

`AddCredentials` does nothing when the URL already has a user name (`xbmc/utils/URIUtils.cpp:1976-1981`). `CMediaSource` holds no
credentials. Item URLs returned to callers have them removed (`Directory.cpp:216-251`).

### Registering without a restart

Stock Kodi has one partial route. `CSMBFile::Open` stores the credentials of any file it opens for the session only
(`xbmc/platform/posix/filesystem/SMBFile.cpp:835-843`). An add-on can therefore open one readable file through
`xbmcvfs.File('smb://user:pass@host/share/file')`, and later plain `smb://` URLs work until exit. It needs an existing file, does
nothing for WebDAV or HTTP, and must be paired with a `passwords.xml` entry for the next start. It is a fallback for the `repack` back
end, not a design to rely on.

### Where a password can leak

* `JSONRPC: Incoming request` logs whole requests when debug logging and the JSON-RPC component are both on. An invalid request is
  logged at error level in all cases (`xbmc/interfaces/json-rpc/JSONRPC.cpp:230`, `:261`). Never send a password by JSON-RPC.
* `-- targetFile: {}` logs an intent URL unredacted at debug level (`XBMCApp.cpp:1375`).
* `SetSourceContent` stores the path verbatim, so a URL with credentials would end up in the database.
* SMB and WebDAV errors use `GetRedacted()`.

For probing, use `xbmcvfs.exists(path + '/')` with credentials in the in-memory URL. `xbmcvfs.listdir` ignores the result of
`GetDirectory` and returns empty lists on failure (`xbmc/interfaces/legacy/ModuleXbmcvfs.cpp:101-107`), so it cannot tell an empty
share from a refused one. A failed lookup from an add-on thread does not open Kodi's password dialog, because
`ProcessRequirements` runs only on the application thread (`Directory.cpp:201-202`).

## 4. First run

### Order of events

`CApplication::Initialize` (`xbmc/application/Application.cpp:552-836`), after the Java launcher has unpacked assets:

1. Language, add-on roots, wait for network, then databases on a worker thread with the splash image shown (570-620).
2. Font cache, windows, add-on migration (643-720).
3. Skin loads, then `WINDOW_SPLASH` is activated (736-751).
4. JSON-RPC is initialised (756).
5. The first window is activated (784-786). Estuary ships `Startup.xml`, so this is `WINDOW_STARTUP_ANIM`
   (`xbmc/addons/Skin.cpp:392-398`), not Home.
6. Library update on startup, if enabled (805).
7. Service add-ons start (818-819).
8. The main loop begins. `Startup.xml` contains only `<onload>ReplaceWindow($INFO[System.StartupWindow])</onload>`, which opens
   Home. Leaving that window sends `GUI_MSG_UI_READY` (`xbmc/windows/GUIWindowStartup.cpp:31-38`), which removes the splash window.

### Service start time

`CServiceAddonManager::Start` runs every enabled service whose library ends in `.py`. The `start` attribute is not read anywhere in
`xbmc/addons` (`xbmc/addons/Service.cpp:51-93`). With the profile login screen on, services wait until a profile loads.

### Showing setup before Home

A stock service cannot reliably do this. It starts just before the main loop, but Python takes time to import, and Home normally
opens first. The expected result is a flash of Home, then setup.

The fix is in the skin overlay and needs no C++. Several `onload` elements with conditions are allowed
(`xbmc/guilib/GUIControlFactory.cpp:582-598`):

```xml
<window>
  <onload condition="Skin.HasSetting(lantern_ready)">ReplaceWindow($INFO[System.StartupWindow])</onload>
  <onload condition="!Skin.HasSetting(lantern_ready)">AlarmClock(lantern_fallback,ReplaceWindow(Home),00:20,silent)</onload>
  <controls> <!-- branded background and a "Preparing" label --> </controls>
</window>
```

The service opens its full-screen window, runs `CancelAlarm(lantern_fallback,true)`, and on completion runs
`Skin.SetBool(lantern_ready)` and activates Home. The alarm matters: without it, a failing service would leave a blank screen.
Leaving `Startup` for the setup window also produces `UI_READY`, so initialisation completes normally.

### Empty library

Estuary shows an `ImageWidget` for Movies, TV shows and Music when `Library.HasContent(...)` is false
(`addons/skin.estuary/xml/Home.xml:104`, `:171`, `:253`). Its text is string 31104, "Your library is currently empty. In order to
populate it with your personal media, enter Files section, add a media source and configure it...", and its button is 31110, "Enter
files section". In the overlay, point that button at the setup add-on so a skipped setup can be resumed.

### Bundled add-ons

`system/addon-manifest.xml` is read by `CAddonMgr::Init` (`xbmc/addons/AddonManager.cpp:130-164`). Add-ons on the list are inserted as
enabled; other add-ons found on disk are inserted as disabled (`xbmc/addons/AddonDatabase.cpp:421-431`).

* A plain entry is a system add-on. It is re-enabled at every start, and the user cannot disable it for good. If it is missing or
  fails to load, `Init()` returns false and Kodi does not start (`AddonManager.cpp:152-161`, `xbmc/ServiceManager.cpp:156`).
* `optional="true"` is enabled on first sight, can be disabled, and is allowed to be missing.

Use `optional="true"` for `service.lantern.setup`. A packaging mistake then costs the setup screen, not the whole app.

### Default settings

| Hook | Use | Limits |
|---|---|---|
| `system/settings/appliance.xml` | Changes defaults, levels and visibility. Loaded last, after platform files (`xbmc/settings/Settings.cpp:294-300`) | Absent in stock. User values in `guisettings.xml` still win |
| `system/advancedsettings.xml` | Network, cache and scanner tuning (`xbmc/settings/AdvancedSettings.cpp:554`) | Read before the user's file, which overrides it. Its contents are written to the log at info level |

`appliance.xml` has the same shape as `system/settings/android.xml`:

```xml
<settings version="1">
  <section id="media"><category id="library"><group id="2">
    <setting id="videolibrary.backgroundupdate"><default>true</default></setting>
  </group></category></section>
</settings>
```

Section, category and group ids must match `system/settings/settings.xml` (this one is at `:1044`). Prefer `appliance.xml` over setting values from the add-on, because it needs no first-run step and leaves "Reset to
default" correct.

## 5. Starting playback

### JSON-RPC

`Player.Open` accepts a library id (`movieid`, `episodeid`), a file, a directory, a playlist or a PVR item, plus `resume` and
`shuffled` options (`xbmc/interfaces/json-rpc/PlayerOperations.cpp:869`). It posts `TMSG_MEDIA_PLAY` and returns `OK` before anything
is opened (`:1100`). Confirm playback with `xbmc.Player().onAVStarted` and treat `onPlayBackError` as failure. A plain file does not
need to belong to a source. For `autoplay`, prefer a library id, so artwork and resume work.

### Android VIEW intents

`CXBMCApp::onNewIntent` (`XBMCApp.cpp:1361-1450`) handles `VIEW` and `GET_CONTENT`.

* `VIEW` on a URL plays it. `videodb://` items get their library data. Playlists are expanded.
* `GET_CONTENT`, or `?showinfo=true`, opens a library window for `videodb://`, `musicdb://` and `special://` playlists.
* `content://` works only if the provider exposes the MediaStore `DATA` column (`:1615-1626`). Many current providers do not.
* The manifest filter includes smb, dav, davs, http, https, ftp and sftp, but not nfs. It also requires a video, audio or image type.
* On a cold start the intent is delayed by a fixed 5 seconds (`Main.java.in:134-141`). It is lost if Kodi has not registered its
  native methods by then, and it can play over first-run setup.
* Only the data URI is used. Extras are ignored, so an intent cannot carry a profile without new Java code.

### Deep links

`KodiDeepLinkActivity` accepts `kodi://` and `kodi://launch`, which start the app. Any other host is logged as an error and ignored. It
cannot play, open a window or configure anything. A fork must change the `kodi` scheme, or it will compete with an installed Kodi.
A provisioning link needs its own Java activity that validates input and writes to the add-on inbox. As that activity would be
exported, any app could call it, so the user must confirm on the TV before a profile is applied.

## 6. Metadata

`metadata.themoviedb.org.python` 3.2.2 and `metadata.tvshows.themoviedb.org.python` contain fixed API keys for TMDB, fanart.tv and Trakt
(movies: `python/lib/tmdbscraper/tmdbapi.py:40`, `fanarttv.py:7`, `traktratings.py:35`; TV: `lib/config.py:19-34`). The movie scraper
also identifies itself as "Kodi Movie scraper by Team Kodi" and can read IMDb pages.

The code is GPL-2.0-or-later, so the scrapers can be shipped and changed. The keys are a separate matter: they were issued to
Team Kodi, and a renamed product using them would present itself to those services as Kodi. If a key were revoked, both
products would lose metadata. Before any public release:

1. Obtain a project key from TMDB and check its terms, including attribution and whether the use counts as commercial. The terms were
   not reviewed here.
2. Put the key in `distro.json` or build configuration, and patch the constants and User-Agent strings at build time.
3. Turn off Trakt, IMDb and fanart.tv features unless keys are obtained for them.
4. Show the TMDB attribution in About.

If the scrapers are modified, consider new add-on ids. Otherwise the bundled repository can update them and restore the original keys.
Using the upstream add-ons unchanged is reasonable for private prototype testing.

### Without a network service

`metadata.local` covers movies, TV shows, music videos, albums and artists. It uses NFO files and local artwork only. An item for which
nothing is found is logged as "won't be added to the library" (`xbmc/video/VideoInfoScanner.cpp:917-921`), so files without an NFO
should be expected to stay out. NFO files are read by the other scrapers too, so TMDB remains the better
default for a library with mixed coverage. A setup step can sample the source and choose `metadata.local` when most items have an NFO.

If TMDB is unreachable, items are not added, and Home stays empty. By default a failed lookup also opens a dialog asking whether to
continue the scan (`DownloadFailed`), which is a poor first impression. `<videoscanner><ignoreerrors>true</ignoreerrors>` in
`system/advancedsettings.xml` avoids it. The setup screen should count results after `OnScanFinished` and offer
"Browse files" when there are none.

## 7. Android permissions

### Local network, API 37

Kodi targets SDK 37 (`cmake/platform/android/android.cmake:7`) and declares `ACCESS_LOCAL_NETWORK` in its manifest. The permission first
appears in API 37 (`/opt/android-sdk/platforms/android-37.0/data/api-versions.xml:27`). `Splash` asks for it and exits the app if it is
refused (`Splash.java.in:603-616`). There is no reference to it in native code, so without it a LAN connection just fails like any
other network error.

* Keep the permission and keep target SDK 37 behaviour in mind: SMB, NFS, WebDAV on the LAN, discovery and the pairing server all
  depend on it.
* Do not ask at launch. Ask when the user starts setup, with a sentence that explains it. An internet-only WebDAV source should not need
  it.
* Python cannot request a permission. A small Java hook is needed. Without one, setup would run on Android 17 and find no devices.
* Android 16 and older do not have this permission, so skip the step there.

### Storage

Kodi's own data does not need a storage permission:

* `special://xbmc` is `getFilesDir()/apk/assets` (`XBMCApp.cpp:1557-1574`).
* `special://home` is under `getExternalFilesDir("")`, with internal storage as a fallback (`:1577-1591`). Both are app-owned.
* A failed permission request ends the app only in `Splash.java.in:157-160`. No native code checks for the permission. The one native
  mention is a log line (`xbmc/platform/android/PlatformAndroid.cpp:70-80`).

What stops working without `MANAGE_EXTERNAL_STORAGE`:

| Feature | Effect |
|---|---|
| `GetLocalDrives` (`xbmc/platform/android/storage/AndroidStorageProvider.cpp:38-56`) | The "External storage" entry can still appear, but lists nothing useful |
| `GetRemovableDrives` (`:58-146`) | USB drives are still detected and named, since this uses `StorageManager`. Reading their files is refused or filtered |
| Disk usage, downloads or screenshots to shared folders | Fail for shared paths, work for app-owned paths |

So the permission is needed only for media on USB or shared device storage. Ask for it when the user picks "USB drive". The intent
`ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION` is missing on some TVs. `Splash` catches that exception and then sends no further
state (`Splash.java.in:133-147`), so stock Kodi waits forever at that point. Our launcher must handle it. `READ_MEDIA_VIDEO` is a
lighter option but would hide NFO and subtitle files; Kodi does not declare it. `RECORD_AUDIO` is unrelated to startup and can be asked
for on first voice search.

## Recommendation

Ranked by value for the interactions they remove against the cost of carrying them.

| Rank | Step | Where | Reason |
|---|---|---|---|
| 1 | Assign content and scan | Python, `VideoLibrary.SetSourceContent` | Native and supported. No SQLite |
| 2 | Launch without storage or microphone prompts | Java launcher | Native code does not need them |
| 3 | Add source and credentials | Native patch A, `xbmcvfs.addSource` | The only gap with no clean workaround |
| 4 | Setup before Home | Skin overlay, `Startup.xml` | Removes the flash of an empty Home |
| 5 | Defaults | `appliance.xml` overlay | No code |
| 6 | Local network and USB permission prompts on demand | Java hook | Python cannot ask |
| 7 | Redact the intent URL in the log | Native patch B, one line | A shared link can contain a password |
| 8 | Scraper keys and identity | Build-time change to the add-ons | Needed before release, not for the prototype |

The smallest native set is patch A and patch B. Everything else is an overlay, Java or Python.

`KodiPort` should test `hasattr(xbmcvfs, 'addSource')`. When it is missing, as in the `repack` back end:

1. Merge entries into `sources.xml` and `passwords.xml` with an atomic rename.
2. For SMB, open one file with credentials so the current session can authenticate.
3. Call `SetSourceContent` with `refresh`.
4. Tell the user that the source appears under Files after the next start. For WebDAV or HTTP with a password, ask for a restart before
   scanning, because the running process cannot learn the password.

### Patch A: `xbmcvfs.addSource(media, name, path, username='', password='') -> bool`

The body runs on the application thread:

```cpp
// credentials first, then the source without them
if (!req.url.GetUserName().empty())
  CPasswordManager::GetInstance().SaveAuthenticatedURL(req.url);
...                                       // return true if the path is already a source
CMediaSource share;
share.FromNameAndPaths(name, {path});     // name made unique, path ends in a slash
req.ok = settings.AddShare(req.media, share);
CGUIMessage msg(GUI_MSG_NOTIFY_ALL, 0, 0, GUI_MSG_UPDATE_SOURCES);
CServiceBroker::GetGUI()->GetWindowManager().SendThreadMessage(msg);
```

It is idempotent, rejects a path that already contains a user name, and rolls back the in-memory entry if the file cannot be written.
`SaveAuthenticatedURL` does not report a failed write, so the add-on should check that `passwords.xml` exists afterwards.

A JSON-RPC `Files.AddSource` was considered. It is the better shape for upstream and easier to call from outside, but it has two
drawbacks. The password would be in the request log. It would also be callable by any client: TCP clients get every permission
(`xbmc/network/TCPServer.cpp:558`), and that server starts with `services.esenabled`, which defaults to true
(`xbmc/network/NetworkServices.cpp:546`, `system/settings/settings.xml:2423`). By default it is not exposed on all interfaces
(`services.esallinterfaces` is false), but other apps on the same device are a concern.

### Patch B: redact the intent URL

```cpp
CLog::Log(LOGDEBUG, "-- targetFile: {}", CURL::GetRedacted(targetFile));   // XBMCApp.cpp:1375
```

## Not verified

* No behaviour was observed at runtime. The first checks to run against a headless build are: a library scan with no loaded source;
  `addSource` followed by `Files.GetSources`; and the `Startup.xml` hand-over, including its fallback alarm.
* Patch A passes `g++ -fsyntax-only -Wall` against this tree with fmt, spdlog and tinyxml2 headers from GitHub, and SWIG generates a
  wrapper for it. It has not been linked or run. Patch B was not compiled.
* How Android 17 enforces `ACCESS_LOCAL_NETWORK` for sockets, and for a listening server in particular, was not tested.
* File access on USB drives without all-files access varies by Android version and vendor, and was not tested.
* The TMDB, fanart.tv and Trakt terms were not read.

## Appendix: patch A in full

Against `d686683a55d5`. `git apply --check` passes.

```diff
diff -ru a/xbmc/interfaces/legacy/ModuleXbmcvfs.cpp b/xbmc/interfaces/legacy/ModuleXbmcvfs.cpp
--- a/xbmc/interfaces/legacy/ModuleXbmcvfs.cpp
+++ b/xbmc/interfaces/legacy/ModuleXbmcvfs.cpp
@@ -10,15 +10,88 @@
 
 #include "FileItem.h"
 #include "FileItemList.h"
+#include "GUIUserMessages.h"
 #include "LanguageHook.h"
+#include "MediaSource.h"
+#include "PasswordManager.h"
+#include "ServiceBroker.h"
 #include "URL.h"
 #include "Util.h"
 #include "filesystem/Directory.h"
 #include "filesystem/File.h"
 #include "filesystem/SpecialProtocol.h"
+#include "guilib/GUIComponent.h"
+#include "guilib/GUIWindowManager.h"
+#include "messaging/ApplicationMessenger.h"
+#include "settings/MediaSourceSettings.h"
 #include "utils/FileUtils.h"
+#include "utils/StringUtils.h"
 #include "utils/URIUtils.h"
 
+#include <algorithm>
+#include <string>
+#include <vector>
+
+namespace
+{
+struct AddSourceRequest
+{
+  std::string media;
+  std::string name;
+  CURL url;
+  bool ok{false};
+};
+
+// Runs on the application thread: the source lists have no lock of their own.
+void AddSourceOnAppThread(void* userptr)
+{
+  auto& req = *static_cast<AddSourceRequest*>(userptr);
+  auto& settings = CMediaSourceSettings::GetInstance();
+  std::vector<CMediaSource>* sources = settings.GetSources(req.media);
+  if (!sources)
+    return;
+
+  CURL plain(req.url);
+  plain.SetDomain("");
+  plain.SetUserName("");
+  plain.SetPassword("");
+  std::string path = plain.Get();
+  URIUtils::AddSlashAtEnd(path);
+
+  // Stored first so that anything the GUI refresh lists can authenticate.
+  if (!req.url.GetUserName().empty())
+    CPasswordManager::GetInstance().SaveAuthenticatedURL(req.url);
+
+  for (const auto& source : *sources)
+  {
+    if (URIUtils::PathEquals(source.strPath, path, true))
+    {
+      req.ok = true; // already present, so applying a profile twice is harmless
+      return;
+    }
+  }
+
+  std::string name = req.name;
+  for (int i = 2; std::ranges::any_of(*sources, [&name](const CMediaSource& s)
+                                      { return StringUtils::EqualsNoCase(s.strName, name); });
+       ++i)
+    name = StringUtils::Format("{} ({})", req.name, i);
+
+  CMediaSource share;
+  share.FromNameAndPaths(name, {path});
+  req.ok = settings.AddShare(req.media, share);
+  if (!req.ok)
+  {
+    settings.DeleteSource(req.media, share.strName, share.strPath, true);
+    return;
+  }
+
+  CGUIMessage msg(GUI_MSG_NOTIFY_ALL, 0, 0, GUI_MSG_UPDATE_SOURCES);
+  if (CGUIComponent* gui = CServiceBroker::GetGUI())
+    gui->GetWindowManager().SendThreadMessage(msg);
+}
+} // unnamed namespace
+
 namespace XBMCAddon
 {
 
@@ -53,6 +126,35 @@
       return XFILE::CFile::Exists(path, false);
     }
 
+    // add a media source without a restart
+    bool addSource(const String& media,
+                   const String& name,
+                   const String& path,
+                   const String& username,
+                   const String& password)
+    {
+      DelayedCallGuard dg;
+      AddSourceRequest req{media, name, CURL(path)};
+      if (name.empty() || req.url.GetProtocol().empty() || !req.url.GetUserName().empty() ||
+          (!username.empty() && !CPasswordManager::GetInstance().IsURLSupported(req.url)))
+        return false;
+
+      const size_t sep = username.find('\\');
+      if (sep != std::string::npos && req.url.IsProtocol("smb"))
+      {
+        req.url.SetDomain(username.substr(0, sep));
+        req.url.SetUserName(username.substr(sep + 1));
+      }
+      else
+        req.url.SetUserName(username);
+      req.url.SetPassword(password);
+
+      KODI::MESSAGING::ThreadMessageCallback callback{&AddSourceOnAppThread, &req};
+      CServiceBroker::GetAppMessenger()->SendMsg(TMSG_CALLBACK, -1, -1,
+                                                 static_cast<void*>(&callback));
+      return req.ok;
+    }
+
     // make legal file name
     String makeLegalFilename(const String& filename)
     {
diff -ru a/xbmc/interfaces/legacy/ModuleXbmcvfs.h b/xbmc/interfaces/legacy/ModuleXbmcvfs.h
--- a/xbmc/interfaces/legacy/ModuleXbmcvfs.h
+++ b/xbmc/interfaces/legacy/ModuleXbmcvfs.h
@@ -106,6 +106,14 @@
     bool rename(const String& file, const String& newFile);
 #endif
 
+    /// Add a media source to the running instance and store it, with optional
+    /// credentials kept in the password manager. Not reachable over JSON-RPC.
+    bool addSource(const String& media,
+                   const String& name,
+                   const String& path,
+                   const String& username = emptyString,
+                   const String& password = emptyString);
+
 #ifdef DOXYGEN_SHOULD_USE_THIS
   ///
   /// \ingroup python_xbmcvfs
```

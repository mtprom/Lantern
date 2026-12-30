# Film and series metadata

Source: Kodi 22.0rc2, commit `d686683a55d5`, paths relative to its `xbmc` folder. Behaviour marked "tested" was seen on the patched Kodi 22 for
Linux with the test library. The real TMDB was never contacted, and nothing here ran on Android.

## The problem

Kodi leaves a film out of its library if the scraper returns nothing, whether TMDB has no match or cannot be reached. Most people's files have no NFO, so a
TV without internet ended with "Everything is added. Titles: 0".

## The solution

`metadata.lantern.movies` and `metadata.lantern.tvshows` are built from the TMDB scrapers bundled with Kodi by `tools/lanternlib/scrapers.py`. The build
stops with an error if the upstream files no longer look as expected. They search TMDB like the originals. If that finds nothing, they answer with the title
and year from the file name. The bundled scrapers stay in the build, unused.

The first scan never waits for a decision. A film shows up with its file name, and its database id says why:

| Id type | Meaning | Retried |
| --- | --- | --- |
| `lantern.pending` | TMDB did not answer | yes, by `rematch.py` in the setup add-on, once TMDB answers |
| `lantern.unmatched` | TMDB answered and has no such title | no; Kodi's own Refresh searches again |

* After one network failure the scrapers treat TMDB as down for 60 seconds (window property `lantern_tmdb_down`). Otherwise each file would wait for the
  8 second timeout.
* `rematch.py` works in batches of 20 through `VideoLibrary.RefreshMovie` and `RefreshTVShow`. It rests while Kodi scans or plays and while the setup
  screen is open. Each title is asked once per session. If the scraper has no details, Kodi keeps the entry as it is
  (`video/jobs/VideoLibraryRefreshingJob.cpp`). The play count survives a match (tested).
* Each fallback id ends in a random part. Kodi 22 joins films with equal ids into versions of one film, so ids made only from the title could hide a file.

## Episodes

Kodi matches an episode file by season and number, or by air date, against the list the scraper returns. The scraper is not told the show's folder. By the
time the list is asked for, the show is stored, so ours reads the folders from `tvshowlinkpath` in the video database (read only), lists the files, and
answers with exactly the episodes their names contain. The name patterns follow `settings/AdvancedSettings.cpp`.

## API key

`tmdb_api_key` in `distro/distro.json` is the only place for a key of our own: empty, or 32 hexadecimal digits. While it is empty, the build uses the key
that Team Kodi ships in its scrapers and prints a warning. A release needs its own key from TMDB. The fanart.tv and Trakt keys in the series
scraper also belong to Team Kodi and have no setting yet.

## Scans

* `VideoLibrary.SetSourceContent` with `refresh: true` queues a scan of that folder. Queued scans run one after another. `VideoLibrary.Scan`
  instead stops a scan that is running. The setup add-on therefore uses `refresh` for new folders, and asks for a full scan only when none is running.
* When the scan ends, the setup screen compares the files it can play with the files in the library. If some are missing it scans once more, and only then
  says how many are missing and offers "Browse files".
* The add-on reads Kodi's database but no longer writes to it. Opening it read only during a scan can fail with "attempt to write a readonly
  database", because SQLite finds Kodi's journal. The read is tried up to ten times, 200 ms apart.

## Two bugs in Kodi 22 found on the way

Neither is patched. Both proposals are untested.

**A scraper call can get lost.** `CScriptInvocationManager::GetLanguageInvoker` resets the state of a reused interpreter
(`interfaces/generic/ScriptInvocationManager.cpp:185`) while its thread may not have checked that state yet
(`LanguageInvokerThread.cpp:109`). The thread then sees something other than "done" and ends, and the new call never runs. The log says "No information
found" for one file. Seen once in three full test runs. Proposal: do the reset, and the change of `m_script` and `m_args`, inside
`CLanguageInvokerThread::execute()` while holding `m_mutex`. Until then the extra scan above recovers the file. Without the setup screen, the
scan at the next start does. Switching interpreter reuse off would avoid the race, but starts a new interpreter for every call.

**Kodi can hang while quitting.** On the main thread, `CJobManager::CancelJobs` (`jobs/JobManager.cpp:105`) waits for all workers. A weather job that ends
at that moment sends the main thread a message and waits for the answer (`weather/WeatherManager.cpp:289`, last argument `true`), so both wait for ever. No weather
add-on is needed. Seen by stack trace. The same test also hung in 2 of 6 runs before our scrapers existed. Proposal: send that message without waiting. Settings are already saved at that point.

## Limits

* TMDB can match a home video to a film with a similar name. Kodi's own scraper does the same.
* A show with a `tvshow.nfo` but episodes without one, and music videos without NFO files, can still be left out. The setup screen then says so.

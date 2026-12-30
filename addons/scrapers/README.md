# Our film and series scrapers

`metadata.lantern.movies` and `metadata.lantern.tvshows` are made at build time by `tools/lanternlib/scrapers.py`: a copy of the TMDB scrapers
bundled with Kodi, plus the files here. Upstream files are changed only where `scrapers.py` says so: id, name and version in `addon.xml`, the entry point,
and the API key if `tmdb_api_key` in `distro/distro.json` is not empty. The original licence texts and file headers stay.

Why they exist: Kodi leaves a film out of the library if the scraper finds nothing or has no internet. Ours answers with the title and year from the
file name instead. Kodi's id table then says which entries are not real matches:

| Id type | Meaning | What happens later |
| --- | --- | --- |
| `lantern.pending` | TMDB could not be reached | `rematch.py` in the setup add-on asks Kodi to refresh it once TMDB answers |
| `lantern.unmatched` | TMDB answered, but knows nothing under this name | nothing by itself; Refresh in Kodi searches again |

For series the episode numbers come from the file names in the folders that Kodi has linked to the show.

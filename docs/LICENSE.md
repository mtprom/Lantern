# Licences

The app and the source bundle as a whole are under the GNU General Public License, version 3 or later (`LICENSE`). Kodi itself is
GPL-2.0-or-later, but the build links Samba and an FFmpeg configured with version 3, and some files of the home screen are GPL-3.0-or-later.

| Files | Licence |
| --- | --- |
| `distro/overlay/addons/skin.estuary/xml/Home.xml` and `Includes_Lantern.xml` | GPL-3.0-or-later |
| Icons in `distro/overlay/addons/skin.estuary/media/lantern/` | GPL-3.0-or-later |
| Other files in `distro/overlay/addons/skin.estuary/` | changed Estuary files: GPL version 2, colours and artwork CC BY-SA 4.0 |
| `distro/patches/` | the licence of the changed Kodi file, GPL-2.0-or-later |
| `distro/addons/*.zip` | Upstream Python add-ons under their original licences listed in `NOTICE` and each archive's `addon.xml` |
| Everything else: `addons/`, `android/`, `ci/`, `distro/`, `docs/`, `tests/`, `tools/` | GPL-2.0-or-later, `LICENSES/GPL-2.0-or-later.txt` |

`metadata.lantern.movies` and `metadata.lantern.tvshows` are made at build time from Team Kodi's scrapers and keep their licences:
GPL-2.0-or-later for films, GPL-3.0-or-later for series.

`NOTICE` names the parts made by others. `LICENSES/THIRD-PARTY.txt` holds the notices of the libraries, collected by
`tools/lantern notices`. The app contains these four texts in `licenses/`.

Two add-ons that Kodi ships, `metadata.generic.albums` and `metadata.generic.artists`, say GPL-2.0-only, and Estuary says "Version 2.0"
without "or later". They are separate programs that Kodi loads, and Kodi's own builds combine them in the same way. This has not
been checked by a lawyer.

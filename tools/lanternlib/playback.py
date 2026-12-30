# SPDX-License-Identifier: GPL-3.0-or-later
"""Adapt the pinned Umbrella release when assembling Lantern's overlay.

Keep upstream archives intact. Abort a build on changed patch anchors instead of
silently dropping an integration when advancing the version pin.
"""
import re
from pathlib import Path
from xml.etree import ElementTree as ET

from .config import LanternError

ROOT = 'addons/plugin.video.umbrella/resources/'
LIB = 'lib/modules/'
NOTICE = 'Modified by Lantern on 2026-12-30 for bundled provider discovery and playback.'
DEFAULTS = {
    'provider.external.enabled': 'true', 'external_provider.name': 'cocoscrapers',
    'external_provider.module': 'script.module.cocoscrapers',
    'torbox.enable': 'true', 'alldebrid.enable': 'false', 'realdebrid.enable': 'false',
    'offcloud.enable': 'false', 'premiumize.enable': 'false',
    'umbrella.externalWarning': 'true', 'umbrella.colorSecond': 'true',
    'context.useUmbrellaContext': 'false', 'general.checkAddonUpdates': 'false',
    'bookmarks': 'true', 'bookmarks.auto': 'true', 'subtitles': 'false',
    'play.mode.movie': '1', 'play.mode.tv': '1', 'sources.useonlyone': 'true',
    'enable.playnext': 'true', 'playnext.method': '3', 'skip.intro.enable': 'true',
    'playnext.time': '15', 'playnext.segment.fallback': '15',
    'playnext.default.action': '0', 'playnext.background.color': 'FF1D1922',
    'torrent.remove.uncached': 'true', 'terminate.onCloud.sources': 'false',
    'remove.duplicates.popup': 'true', 'torbox.saveToCloud': 'true',
    'progress.dialog': '0', 'dialogs.useumbrelladialog': 'false',
    # Upstream treats quality as a ceiling. Keep 4K eligible, then rank below 720p.
    'hosts.quality': '0', 'imdb.Moviemeta.check': 'false',
    'sources.highlight.color': 'FFC0AFCF', 'scraper.dialog.color': 'FFC0AFCF',
    'highlight.color': 'FFC0AFCF', 'sources.torbox.color': 'FFC0AFCF',
}
for key, color in list(DEFAULTS.items()):
    if key.endswith('.color'):
        DEFAULTS[key + '.display'] = f'[COLOR={color}]{color}[/COLOR]'


def once(text, old, new):
    if text.count(old) != 1:
        raise LanternError(f'Umbrella patch expected one occurrence of {old!r}')
    return text.replace(old, new)


def section(text, start, end, new):
    try:
        first = text.index(start)
        last = text.index(end, first)
    except ValueError as exc:
        raise LanternError(f'Umbrella patch failed between {start!r} and {end!r}') from exc
    return text[:first] + new + text[last:]


def settings(text):
    for key, value in DEFAULTS.items():
        expression = r'(<setting id="' + re.escape(key) + r'"[^>]*>\s*(?:<level>\d+</level>\s*)?)<default(?:\s*/>|>[^<]*</default>)'
        text, count = re.subn(expression, lambda m: m[1] + f'<default>{value}</default>', text)
        if count != 1:
            raise LanternError(f'Umbrella default missing or ambiguous: {key}')
    return text


def provider_path(text):
    # special://home/addons only sees user installs. Kodi resolves system add-ons too.
    return once(text, "control.transPath('special://home/addons/%s/lib' % getSetting('external_provider.module', ''))",
                "control.joinPath(control.addonPath(getSetting('external_provider.module')), 'lib')")


def source_icons(text):
    text = once(text, 'from resources.lib.modules.control import joinPath,',
                'from resources.lib.modules.control import addonPath, joinPath,')
    text = once(text, "'Torbox': 'TB'", "'TorBox': 'TB'")
    return text.replace("transPath('special://home/addons/plugin.video.umbrella/resources/skins/",
                        "joinPath(addonPath('plugin.video.umbrella'), 'resources/skins/")


def sources(text):
    text = once(provider_path(text), 'from resources.lib.modules import source_preferences',
                'from resources.lib.modules import source_preferences, lantern_sources')
    text = once(text, 'self.isPrescrape = False', 'self.isPrescrape = False\n\t\tself.lantern_cancelled = False')
    text = once(text, "allowed = ['mediatype', 'imdb',", "allowed = ['percent', 'resume_seconds', 'mediatype', 'imdb',")
    text = section(text, '\t\t\tfilter = [] ; uncached_items = []', '\t\t\tif select is None:',
                   """\t\t\tlookup = (title, year, imdb, tmdb, tvdb, season, episode, tvshowtitle, premiered)
\t\t\titems = lantern_sources.ranked(items)
\t\t\tuncached_items = [i for i in items if i.get('source', '').startswith('uncached')]
\t\t\titems = [i for i in items if not i.get('source', '').startswith('uncached')]
""")
    text = once(text, '\t\t\tif not items:\n\t\t\t\tself.url = url',
                '\t\t\tif self.lantern_cancelled: return control.cancelPlayback()\n\t\t\tif not items:\n\t\t\t\tself.url = url')
    text = section(text, '\t\t\tif len(items) > 0:\n\t\t\t\tpreference =', '\t\t\t#try:',
                   """\t\t\tif select != '0':
\t\t\t\turl = self.sourcesAutoPlay(items)
\t\t\t\tif url == 'close://': return control.cancelPlayback()
\t\t\tif not url:
\t\t\t\t# A manual transfer can change availability. Recheck this title on its
\t\t\t\t# next play, while retaining upstream's cached scraper responses.
\t\t\t\tif uncached_items: providerscache.remove(self.getSources, *lookup)
\t\t\t\treturn self.sourceSelect(title, items or uncached_items, uncached_items, self.meta)
""")
    text = section(text, '\tdef sourcesAutoPlay(self, items):', '\tdef sourcesResolve(',
                   '\tdef sourcesAutoPlay(self, items):\n\t\treturn lantern_sources.resolve(self, items, control, playable_url)\n\n')
    text = once(text, 'player.Player().play_source(\n\t\t\t\t\t\ttitle,',
                'lantern_sources.history(control.dataPath, meta, resolve_items[i])\n\t\t\t\t\tplayer.Player().play_source(\n\t\t\t\t\t\ttitle,')
    text = section(text, '\t\t\t#progressDialog = control.progressDialog if', '\t\t\ttrakt_aliases = self.prepareSources_dialog',
                   """\t\t\tprogressDialog = lantern_sources.Progress(self, control)
\t\t\tdebrid_message = 'Checking availability'
\t\t\tprogressDialog.update(0)
""")
    text = once(text, 'if len(self.sources) > 0: self.sourcesFilter(None if scrape_stopped else progressDialog)',
                'if self.lantern_cancelled: self.sources = []\n\t\telif self.sources: self.sourcesFilter(progressDialog)')
    text = once(text, 'if not self.isPrescrape: control.busy()',
                'if not self.isPrescrape and progressDialog is None: control.busy()')
    text = once(text, 'if getSetting(\'remove.duplicates.popup\') != \'true\':',
                "if not self.isPrescrape and getSetting('remove.duplicates.popup') != 'true':")
    # Hidden lookups must not dismiss the visible player's busy dialog.
    start, end = text.index('\tdef getSources_dialog('), text.index('\tdef filter_dupes(')
    text = text[:start] + text[start:end].replace('control.hide()', 'if not self.isPrescrape: control.hide()') + text[end:]
    return text


def torbox(text):
    # Failed request exceptions can contain the user's API token in the URL.
    text = once(text, """log_utils.log('torbox error', f"{e}\\n{response.text}")""",
                """log_utils.log('TorBox HTTP status %s' % response.status_code)""")
    # If a task for the same hash already exists, it may belong to the user.
    # Only delete a manual download when the user explicitly chooses Delete.
    text = once(text, 'def _return_failed(message=getLS(33586)):',
                'def _return_failed(message=getLS(33586), delete=False):')
    text = once(text, 'self.delete_torrent(transfer_id)',
                'if delete and transfer_id: self.delete_torrent(transfer_id)')
    text = once(text, 'return _return_failed(getLS(40014))', 'return _return_failed(getLS(40014), delete=True)')
    text = once(text, '\t\t\tif torrent_id: self.delete_torrent(torrent_id)\n', '')
    text = once(text, 'transfer_info = self.list_transfer(transfer_id)\n\t\t\tfile_size',
                'transfer_info = self.list_transfer(transfer_id)\n\t\t\tif not transfer_info: return _return_failed()\n\t\t\tfile_size')
    text = once(text, "torrent_info = torrent_info['data']", "torrent_info = (torrent_info or {}).get('data')")
    return section(text, "\t\t\tlog_utils.error('TorBox: Error RESOLVE MAGNET", '\t\t\treturn None',
                   "\t\t\tlog_utils.log('TorBox could not resolve this source')\n")


def player(text):
    # Read playback hints before the upstream metadata merge and keep them
    # out of the show metadata used when building the next episode's queue.
    text = once(text, "self._playback_folder = control.infoLabel('Container.FolderPath')",
                """self._playback_folder = control.infoLabel('Container.FolderPath')
\t\tfrom resources.lib.modules.lantern_sources import resume_hint
\t\tself.lantern_resume = resume_hint(meta)
\t\tif isinstance(meta, dict):
\t\t\tmeta = {k: v for k, v in meta.items() if k not in ('percent', 'resume_seconds')}""")
    text = once(text, "if self.offset == '-1':",
                """if self.lantern_resume and self.offset != '-1':
\t\t\t\tself.offset, self.resume_percent = self.lantern_resume
\t\t\t\tself.trakt_resume_percent = self.mdblist_resume_percent = self.resume_percent
\t\t\tif self.offset == '-1':""")
    text = once(text, "_resume_source = getSetting('scrobble.source')",
                "_resume_source = '0' if self.lantern_resume else getSetting('scrobble.source')")
    text = once(text, 'if self.av_started_ran or self.media_type is None: return',
                """if self.av_started_ran or self.media_type is None: return
\t\tif getSetting('subtitles') != 'true':
\t\t\ttry: self.showSubtitles(False)
\t\t\texcept RuntimeError: pass""")
    text = once(text, 'if self.preScrape_triggered == False:',
                'if not self.preScrape_triggered and 0 < self.getRemainingTime() <= 180:')
    # Check the next episode's candidates, but do not create any cloud tasks
    # before the user has accepted the next episode or let the timer expire.
    return once(text, 'sources.Sources().preResolve(next_sources, next_meta)',
                'return next_sources')


def playnext(text):
    # Use playback time, so pausing the episode pauses the countdown as well.
    text = once(text, 'self.duration = self.getTotalTime() - self.getTime()',
                """self.deadline = min(self.getTotalTime(), self.getTime() + int(getSetting('playnext.time')))
\t\tself.duration = max(1, self.deadline - self.getTime())""")
    text = once(text, 'if action in self.closing_actions or action in self.selection_actions:',
                'if action in self.closing_actions: self.onClick(3013)\n\t\telif action in self.selection_actions:')
    text = once(text, 'if control_id == 3013: # Cancel/Close xml dialog',
                """if control_id == 3013:
\t\t\tplayerWindow.clearProperty('umbrella.standalone.next')
\t\t\tplayerWindow.clearProperty('umbrella.preResolved_nextUrl')
\t\t\tcontrol.playlist.clear()""")
    text = text.replace('int(self.getTotalTime()) - int(self.getTime())', 'max(0, int(self.deadline - self.getTime() + 0.99))')
    text = once(text, ' + 0.99)) > 2', ' + 0.99)) > 0')
    return once(text, 'if self.closed: return',
                """if self.closed or monitor.abortRequested(): return
\t\t\tif self.default_action == 0 and self.getTotalTime() - self.getTime() > 2 and self.playing_file == self.getPlayingFile():
\t\t\t\tself.onClick(3011)
\t\t\t\treturn""")


def apply(files):
    if ROOT + 'settings.xml' not in files:
        return
    def patch(name, transform):
        path = ROOT + name
        text = transform(files[path].decode('utf-8-sig').replace('\r\n', '\n'))
        if name.endswith('.xml'):
            text = re.sub(r'^(<\?xml[^>]*\?>\s*)?', lambda m: m[0] + '<!-- ' + NOTICE + ' -->\n', text, count=1)
            ET.fromstring(text)
        else:
            text = '# ' + NOTICE + '\n' + text
            compile(text, path, 'exec')
        files[path] = text.encode('utf-8')

    patch('settings.xml', settings)
    patch(LIB + 'client.py', provider_path)
    patch(LIB + 'sources.py', sources)
    patch(LIB + 'router.py', lambda s: once(s, "elif action and action.startswith('play_'):",
          """elif action == 'lantern_prefetch':
\t\tfrom resources.lib.modules import lantern_sources
\t\tlantern_sources.prefetch(params)
\telif action and action.startswith('play_'):"""))
    patch('lib/debrid/torbox.py', torbox)
    patch(LIB + 'player.py', player)
    patch('lib/windows/source_results.py', source_icons)
    patch('lib/windows/uncached_results.py', source_icons)
    patch('lib/windows/playnext.py', playnext)
    patch('skins/Default/1080i/playnext.xml', lambda s: once(
        once(s, '$ADDON[plugin.video.umbrella 33486]', 'Cancel autoplay'),
        '$INFO[Player.TimeRemaining(m:ss)]', '$INFO[Window().Property(remaining)]s'))
    files[ROOT + LIB + 'lantern_sources.py'] = Path(__file__).with_name('lantern_sources.py').read_bytes()

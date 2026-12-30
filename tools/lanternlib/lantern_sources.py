# SPDX-License-Identifier: GPL-3.0-or-later
"""Runtime helpers packaged into Umbrella. Keep database records free of URLs and tokens."""

import os
import re
import sqlite3
from math import isfinite
from threading import Thread
from time import time

QUALITY = {'1080p': 0, '720p': 1, '4k': 2, '2160p': 2, 'sd': 3, 'cam': 5}
ENGLISH = re.compile(r'\b(?:eng(?:lish)?[ .-]*(?:subs?|subtitles?|srt|cc)|(?:subs?|subtitles?|cc)[ .-]*eng(?:lish)?)\b', re.I)


def resume_hint(meta):
    """Use the detail page's exact bookmark or a percentage of the actual stream."""
    if not isinstance(meta, dict):
        return None
    for name in ('resume_seconds', 'percent'):
        try:
            value = float(meta.get(name))
        except (ValueError, TypeError, OverflowError):
            continue
        if not isfinite(value) or value <= 0:
            continue
        if name == 'resume_seconds':
            return value, None
        if value < 100:
            # Umbrella treats zero as "no seek". A nonzero marker enables its
            # _seek_resume callback, which gets the runtime from the open file.
            return 1.0, value
    return None


def available(item):
    return (str(item.get('debrid', '')).lower() == 'torbox'
            and item.get('source') in ('cached torrent', 'cached (pack) torrent')
            and not item.get('cloud_folder'))


def subtitles(item):
    tracks = item.get('subtitles') or item.get('subtitle_languages') or []
    if isinstance(tracks, str):
        tracks = re.split(r'[, /|]+', tracks)
    if isinstance(tracks, (list, tuple, dict)):
        for track in tracks:
            if isinstance(track, dict):
                track = track.get('language')
            if str(track).lower() in ('en', 'eng', 'english', 'en-us', 'en-gb'):
                return 0
    text = '{} {}'.format(item.get('name'), item.get('info')).replace('_', ' ')
    return 1 if ENGLISH.search(text) else 2


def release(item):
    """Match a release group across episode numbers without retaining filenames."""
    name = str(item.get('name', '')).lower()
    name = re.sub(r'\.(mkv|avi|mp4|m4v)$', '', name)
    match = re.search(r'-([a-z0-9]{2,24})$', name)
    return match[1] if match else ''


def identity(meta):
    is_episode = meta.get('episode') not in (None, '', 'None')
    for key in ('tmdb', 'imdb', 'tvdb'):
        if meta.get(key) not in (None, '', '0', 0, 'None'):
            prefix = ('tv' if is_episode else 'movie') + ':' + key + ':' + str(meta[key])
            return (prefix + ':' + str(meta.get('season')), str(meta.get('episode'))) if is_episode else (prefix, '')
    return None


def history(directory, meta, item=None):
    key = identity(meta)
    if not key:
        return '', '', ''
    try:
        db = sqlite3.connect(os.path.join(directory, 'lantern_choices.db'), timeout=0.25)
        try:
            with db:
                db.execute('CREATE TABLE IF NOT EXISTS choices (title TEXT, episode TEXT, hash TEXT, release TEXT, PRIMARY KEY (title, episode))')
                if item is not None and item.get('hash'):
                    db.execute('INSERT OR REPLACE INTO choices VALUES (?, ?, ?, ?)',
                               key + (str(item['hash']).lower(), release(item)))
                exact = db.execute('SELECT hash FROM choices WHERE title=? AND episode=?', key).fetchone()
                recent = db.execute('SELECT hash, release FROM choices WHERE title=? ORDER BY rowid DESC LIMIT 1', (key[0],)).fetchone()
                return (exact or ('',)) + (recent or ('', ''))
        finally:
            db.close()
    except sqlite3.Error:
        return '', '', ''


def ranked(items, previous=('', '', ''), preferred=None):
    exact, pack, group = previous
    preferred = (preferred or {}).get('hash', '')
    def order(item):
        digest = str(item.get('hash') or '').lower()
        return (not (exact and digest == exact), not (preferred and digest == preferred),
                not (pack and digest == pack), QUALITY.get(str(item.get('quality')).lower(), 4),
                subtitles(item), not (group and release(item) == group))
    return sorted(items, key=order)


def candidates(items, meta, directory, preferred=None):
    ordered = ranked((item for item in items if available(item)), history(directory, meta), preferred)
    attempts, seen = [], set()
    for item in ordered:
        digest = str(item.get('hash') or item.get('url') or '').lower()
        if digest and digest not in seen:
            seen.add(digest)
            attempts.append(item)
            if len(attempts) == 3:
                break
    return attempts


class Progress:
    """Use Kodi's cancelable dialog, or no UI while warming the provider cache."""
    def __init__(self, owner, control):
        self.owner = owner
        self.dialog = None if owner.isPrescrape else control.progressDialog
        if self.dialog:
            self.dialog.create('Finding sources', '')

    def update(self, percent, *args):
        if self.dialog:
            self.dialog.update(min(100, percent), 'Checking availability' if percent >= 100 else 'Finding sources')

    def close(self):
        if self.dialog:
            self.dialog.close()

    def iscanceled(self):
        if self.dialog and self.dialog.iscanceled():
            self.owner.lantern_cancelled = True
            return True
        return False


def resolve(owner, items, control, playable_url):
    from resources.lib.modules import source_preferences
    options = candidates(items, owner.meta, control.dataPath, source_preferences.get(owner.meta))
    if not options:
        return None
    dialog = control.progressDialog
    dialog.create('Starting playback', '')
    try:
        for index, item in enumerate(options, 1):
            if control.monitor.abortRequested() or dialog.iscanceled():
                return 'close://'
            dialog.update(int(100 * (index - 1) / len(options)), 'Checking availability  %d of %d' % (index, len(options)))
            # Kodi dialogs run on the calling thread. Keep polling Back while
            # waiting for a network request, and discard late answers on exit.
            result = []
            def attempt(source, output):
                try:
                    output.append(owner.sourcesResolve(source))
                except Exception:
                    output.append(None)
            worker = Thread(target=attempt, args=(item, result), daemon=True)
            worker.start()
            while worker.is_alive():
                if control.monitor.abortRequested() or dialog.iscanceled():
                    return 'close://'
                worker.join(0.1)
            if control.monitor.abortRequested() or dialog.iscanceled():
                return 'close://'
            url = result[0] if result else None
            if playable_url(url):
                dialog.update(100, 'Starting playback')
                history(control.dataPath, owner.meta, item)
                return url
    finally:
        dialog.close()


def prefetch(params):
    """RunPlugin already executes in the background. Reuse Umbrella's normal cache key."""
    from resources.lib.modules import control, sources
    from resources.lib.modules.playback_metadata import normalize
    from resources.lib.database import providerscache
    if not control.setting('torboxtoken') or not params.get('title') or not params.get('imdb'):
        return
    lock = 'lantern.prefetch.started'
    if time() - float(control.homeWindow.getProperty(lock) or 0) < 60:
        return
    control.homeWindow.setProperty(lock, str(time()))
    try:
        owner = sources.Sources()
        owner.isPrescrape = True
        owner.meta = normalize(params.get('meta'))
        show = params.get('tvshowtitle')
        owner.mediatype = 'episode' if show else 'movie'
        if show:
            show = owner.getTitle(show)
            if owner.useTitleSubs:
                show = owner.subTitle(show)
            owner.total_seasons, owner.season_isAiring = owner.get_season_info(
                params['imdb'], params.get('tmdb'), params.get('tvdb'), owner.meta, params.get('season'))
        providerscache.get(owner.getSources, owner.providercache_hours, owner.getTitle(params['title']),
                           params.get('year'), params['imdb'], params.get('tmdb'), params.get('tvdb'),
                           params.get('season'), params.get('episode'), show, params.get('premiered'))
    finally:
        control.homeWindow.clearProperty(lock)

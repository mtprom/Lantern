"""Offline tests for the bundled Umbrella playback path."""

import sys
import xml.etree.ElementTree as ET
from types import SimpleNamespace as Obj
from unittest.mock import Mock

import pytest

from lanternlib import lantern_sources as policy, playback, vendor


def candidate(name, quality='1080p', **kwargs):
    result = dict(name=name, hash=name.upper(), quality=quality, debrid='TorBox', source='cached torrent')
    result.update(kwargs)
    return result


def test_archive_transformation():
    files = {}
    vendor.install(files)
    playback.apply(files)
    settings = ET.fromstring(files[playback.ROOT + 'settings.xml'])
    values = {s.get('id'): s.findtext('default') for s in settings.iter('setting')}
    assert all(values[key] == value for key, value in playback.DEFAULTS.items())
    assert values['torboxtoken'] == ''
    source = files[vendor.MODULES + 'sources.py']
    assert b'control.addonPath(' in source
    assert b'special://home/addons/%s/lib' not in source
    assert b'lantern_sources.resolve(' in source
    assert b'lantern_prefetch' in files[vendor.MODULES + 'router.py']
    assert b'preResolve(next_sources' not in files[vendor.MODULES + 'player.py']
    assert b'self.showSubtitles(False)' in files[vendor.MODULES + 'player.py']
    assert b'Cancel autoplay' in files[playback.ROOT + 'skins/Default/1080i/playnext.xml']
    assert b'lantern_sources' in files[vendor.MODULES + 'sources.py']


def test_preferences():
    choices = [candidate('unlabeled'), candidate('english', subtitles=['en']),
               candidate('title.ENG.Subs'), candidate('cam', 'CAM'), candidate('hd', '720p'),
               candidate('sd', 'SD'), candidate('uhd', '4K')]
    assert [i['name'] for i in policy.ranked(choices)] == [
        'english', 'title.ENG.Subs', 'unlabeled', 'hd', 'uhd', 'sd', 'cam']


def test_last_release_and_exact_resume(tmp_path):
    episode = {'tmdb': 42, 'season': 1, 'episode': 1}
    chosen = candidate('Show.S01E01-GROUP.mkv', '720p', url='not persisted')
    policy.history(tmp_path, episode, chosen)
    assert policy.candidates([candidate('other'), chosen], episode, tmp_path)[0] == chosen
    following = candidate('Show.S01E02-GROUP.mkv')
    assert policy.candidates([candidate('other'), following], dict(episode, episode=2), tmp_path)[0] == following
    assert policy.history(tmp_path, {'tmdb': 42}) == ('', '', '')
    assert b'not persisted' not in (tmp_path / 'lantern_choices.db').read_bytes()


@pytest.mark.parametrize('result', ['success', 'failure', 'cancel'])
def test_resolution_uses_only_three_distinct_cached_results(tmp_path, monkeypatch, result):
    monkeypatch.setitem(sys.modules, 'resources.lib.modules', Obj(source_preferences=Obj(get=lambda meta: None)))
    dialog = Mock()
    dialog.iscanceled.return_value = result == 'cancel'
    control = Obj(progressDialog=dialog, monitor=Obj(abortRequested=lambda: False), dataPath=tmp_path)
    resolver = Mock(side_effect=[OSError('offline'), None, 'playable' if result == 'success' else None])
    owner = Obj(meta={'tmdb': '33'}, sourcesResolve=resolver)
    choices = [candidate('cloud', cloud_folder=True), candidate('uncached', source='uncached torrent'),
               candidate('other', debrid='Other'), candidate('unknown', source='torrent'),
               candidate('one'), candidate('one'), candidate('two'), candidate('three'), candidate('four')]
    answer = policy.resolve(owner, choices, control, bool)
    assert answer == {'success': 'playable', 'failure': None, 'cancel': 'close://'}[result]
    calls = [call.args[0]['name'] for call in resolver.call_args_list]
    assert calls == ([] if result == 'cancel' else ['one', 'two', 'three'])
    dialog.close.assert_called_once_with()
    assert policy.history(tmp_path, owner.meta)[0] == ('three' if result == 'success' else '')


def test_prefetch_never_opens_dialog():
    owner = Obj(isPrescrape=True)
    progress = policy.Progress(owner, Obj())
    progress.update(20)
    assert not progress.iscanceled()
    progress.close()


def test_no_prefetch_without_authorization(monkeypatch):
    control = Obj(setting=lambda name: '')
    monkeypatch.setitem(sys.modules, 'resources.lib.modules', Obj(control=control, sources=None))
    monkeypatch.setitem(sys.modules, 'resources.lib.modules.playback_metadata', Obj(normalize=None))
    monkeypatch.setitem(sys.modules, 'resources.lib.database', Obj(providerscache=None))
    policy.prefetch({'title': 'Example', 'imdb': 'tt1234'})


@pytest.mark.parametrize("tv", [True, False])
def test_prefetch_uses_same_parameters_as_play(monkeypatch, tv):
    window = Mock()
    window.getProperty.return_value = ''
    owner = Obj(getTitle=str.strip, useTitleSubs=False, get_season_info=lambda *args: (1, False),
                getSources=Mock(), providercache_hours=48)
    control = Obj(setting=lambda name: 'connected', homeWindow=window)
    lookup = Mock()
    monkeypatch.setitem(sys.modules, 'resources.lib.modules',
                       Obj(control=control, sources=Obj(Sources=lambda: owner)))
    monkeypatch.setitem(sys.modules, 'resources.lib.modules.playback_metadata', Obj(normalize=lambda _: {}))
    monkeypatch.setitem(sys.modules, 'resources.lib.database', Obj(providerscache=Obj(get=lookup)))
    params = dict(title=' Example ', year='2020', tmdb='99', imdb='tt1234')
    if tv:
        params.update(season='1', episode='2', tvshowtitle='Series')
    policy.prefetch(params)
    assert owner.isPrescrape
    lookup.assert_called_once_with(owner.getSources, 48, 'Example', '2020', 'tt1234', '99', None,
                                   '1' if tv else None, '2' if tv else None, 'Series' if tv else None, None)
    window.clearProperty.assert_called_once_with('lantern.prefetch.started')


def test_quality_ceiling_keeps_4k_as_fallback():
    # Run the pinned upstream quality filter itself. Upstream setting 1 would
    # otherwise silently remove 4K before the Lantern ordering code sees it.
    import ast
    files = {}
    vendor.install(files)
    playback.apply(files)
    tree = ast.parse(files[vendor.MODULES + 'sources.py'])
    method = next(node for node in ast.walk(tree)
                  if isinstance(node, ast.FunctionDef) and node.name == 'sort_byQuality')
    runtime = {'getSetting': playback.DEFAULTS.get}
    exec(compile(ast.Module([method], type_ignores=[]), 'sources.py', 'exec'), runtime)
    choices = [candidate(q, q) for q in ('4K', 'SD', 'CAM', '1080p', '720p')]
    filtered = runtime['sort_byQuality'](None, choices)
    assert [i['quality'] for i in policy.ranked(filtered)] == ['1080p', '720p', '4K', 'SD', 'CAM']


def test_countdown_and_cancel(monkeypatch):
    files = {}
    vendor.install(files)
    playback.apply(files)
    control = Obj(setting=playback.DEFAULTS.get, playerWindow=Mock(), playlist=Mock())
    player = Obj(isPlaying=lambda: True, getTime=lambda: 1700, getTotalTime=lambda: 1800,
                 getPlayingFile=lambda: 'episode')
    monitor = Obj(abortRequested=lambda: False)
    monkeypatch.setitem(sys.modules, 'xbmc', Obj(Player=lambda: player, Monitor=lambda: monitor))
    monkeypatch.setitem(sys.modules, 'resources.lib.modules.control', control)
    monkeypatch.setitem(sys.modules, 'resources.lib.modules', Obj(tools=None, control=control))
    monkeypatch.setitem(sys.modules, 'resources.lib.windows.base',
                        Obj(BaseDialog=type('Base', (), {'__init__': lambda self, *args: None})))
    runtime = {}
    exec(files[playback.ROOT + 'lib/windows/playnext.py'], runtime)
    window = runtime['PlayNextXML']()
    window.close = Mock()
    window.closing_actions = [92]
    assert window.duration == 15
    window.onAction(92)
    control.playlist.clear.assert_called_once_with()
    window.close.assert_called_once_with()


@pytest.mark.parametrize("meta, expected", [
    ({"percent": "42.3"}, (1.0, 42.3)),
    ({"percent": 42.3, "resume_seconds": 1019}, (1019.0, None)),
    ({"percent": 0}, None),
    ({"percent": 100}, None),
    ({"resume_seconds": "inf", "percent": "NaN"}, None),
    ({}, None),
])
def test_explicit_resume_hint(meta, expected):
    assert policy.resume_hint(meta) == expected


def _method(files, name, method, **runtime):
    import ast
    tree = ast.parse(files[playback.ROOT + name])
    body = next(node for node in ast.walk(tree)
                if isinstance(node, ast.FunctionDef) and node.name == method)
    exec(compile(ast.Module([body], type_ignores=[]), name, 'exec'), runtime)
    return runtime[method]


def test_new_profile_external_provider_and_manual_selection(tmp_path, monkeypatch):
    """Exercise the actual patched provider import and manual dispatch without Kodi."""
    from importlib import import_module
    files = {}
    vendor.install(files)
    playback.apply(files)
    root = tmp_path / 'system' / 'addons' / 'script.module.cocoscrapers'
    package = root / 'lib' / 'cocoscrapers'
    package.mkdir(parents=True)
    (package / '__init__.py').write_bytes(files['addons/script.module.cocoscrapers/lib/cocoscrapers/__init__.py'])
    monkeypatch.setitem(sys.modules, 'cocoscrapers.modules.control', Obj(setting=lambda _: 'false'))
    monkeypatch.delitem(sys.modules, 'cocoscrapers', raising=False)
    monkeypatch.setattr(sys, 'path', list(sys.path))
    control = Obj(addonPath=lambda addon: str(root.parent / addon), joinPath=lambda a, b: a + '/' + b)
    config = playback.DEFAULTS.get
    source = files[vendor.MODULES + 'sources.py'].decode()
    provider = next(line.strip() for line in source.splitlines() if 'path.append(control.joinPath(control.addonPath(' in line)
    exec(provider, {'control': control, 'getSetting': config, 'path': sys.path})
    try:
        assert callable(import_module(config('external_provider.name')).sources)
    finally:
        sys.modules.pop('cocoscrapers', None)
    for name in ('source_results', 'uncached_results'):
        window = 'lib/windows/' + name + '.py'
        assert _method(files, window, 'debrid_name')(None, 'TorBox') == 'TorBox'
        assert _method(files, window, 'debrid_abv')(None, 'TorBox') == 'TB'


def test_failed_manual_transfer_never_deletes_an_existing_download():
    files = {}
    vendor.install(files)
    playback.apply(files)
    control = Mock()
    transfer = _method(files, 'lib/debrid/torbox.py', 'add_uncached_torrent', control=control, getLS=str)
    client = Mock()
    client.create_transfer.return_value = 42
    client.list_transfer.return_value = None
    assert transfer(client, 'test') is False
    client.delete_torrent.assert_not_called()


def test_selected_resume_uses_actual_runtime():
    files = {}
    vendor.install(files)
    playback.apply(files)
    seek = _method(files, 'lib/modules/player.py', '_seek_resume', getSetting=lambda _: '1')
    player = Mock(onPlayBackStopped_ran=False, scrobble_sent=False)
    player.isPlayingVideo.return_value = True
    player.getTotalTime.return_value = 3000
    player.offset, player.resume_percent = policy.resume_hint({'percent': 42.3})
    player.trakt_resume_percent = player.resume_percent
    assert seek(player)
    player.seekTime.assert_called_once_with(pytest.approx(1269.0))

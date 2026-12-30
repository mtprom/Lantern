# SPDX-License-Identifier: GPL-3.0-or-later
"""Run provider device sign-in from Lantern, inside the provider's Python interpreter."""

from resources.lib.modules import control


def run(action):
    window = control.homeWindow
    window.clearProperty("ln.authDone")
    window.setProperty("ln.authStarted", "1")
    try:
        if action in ("lantern_tb_auth", "lantern_tb_revoke"):
            from resources.lib.debrid.torbox import TorBox
            client = TorBox()
            if action == "lantern_tb_auth":
                if client.auth(lantern=True):
                    control.setSetting("torbox.enable", "true")
            else:
                client.remove_auth(lantern=True)
                control.setSetting("torbox.enable", "false")
            return
        from resources.lib.modules import trakt
        connect = action == "lantern_auth"
        if connect:
            if not trakt.traktAuth(lantern=True):
                return  # User cancelled, or the service was unavailable.
        else:
            trakt.traktRevoke()
            window.clearProperty("umbrella.trakt.access_token")
        source, label = ("1", "Trakt") if connect else ("0", "Local")
        control.setSettingsDict({
            "indicators.alt": source, "indicators": label,
            "scrobble.source": source, "scrobble": label,
            "trakt.markwatched": "true" if connect else "false",
            "trakt.readonly": "false",
        })
    finally:
        window.setProperty("umbrella.updateSettings", "true")
        window.clearProperty("umbrella_settings")
        control._settings_cache = control._UNSET
        control._settings_cache_raw = None
        window.setProperty("ln.authDone", "1")

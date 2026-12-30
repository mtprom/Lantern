"""Plan and apply a profile through a port (see kodiport.KodiPort for the real one).

Order matters: everything is read and probed first, then written, and any failure while writing puts back what was
there before. Nothing here logs or raises text that contains a password.
"""
from collections import namedtuple

from . import media, xmlstore

# kind: unreachable, login, notfound, tls or other
Plan = namedtuple("Plan", "profile bindings")          # bindings: ((source, url, content), ...)
# folders: ((kind, url), ...) with kind video or music; bound: the (url, content) pairs that are new
Result = namedtuple("Result", "changed folders bound needs_restart sources_visible registered")


class ProbeError(Exception):
    def __init__(self, kind, where=""):
        super().__init__("%s: %s" % (kind, where))
        self.kind = kind
        self.where = where


class ApplyError(Exception):
    """problems is a list of (source name, kind)."""

    def __init__(self, message, problems=()):
        super().__init__(message)
        self.problems = list(problems)

    @property
    def retryable(self):
        return any(kind == "unreachable" for _, kind in self.problems)


def make_plan(profile, port):
    """Probe every source. Raises ApplyError naming every source that failed; writes nothing."""
    bindings, problems = [], []
    for source in profile.sources:
        def lister(url, source=source):
            try:
                return port.list_dir(url, source.username, source.password)
            except ProbeError:
                return [], []
        try:
            listing = port.list_dir(source.url, source.username, source.password)
        except ProbeError as err:
            problems.append((source.name, err.kind))
            continue
        if source.content == "mixed":
            found = media.split_mixed(lister, source.url, listing)
        else:
            found = [(source.url, source.content)]
        bindings.extend((source, url, content) for url, content in found)
    if problems:
        raise ApplyError("could not open " + ", ".join("%s (%s)" % p for p in problems), problems)
    return Plan(profile, tuple(bindings))


def _source_entries(plan):
    entries = []
    for source in plan.profile.sources:
        mine = [(url, content) for owner, url, content in plan.bindings if owner is source]
        if not mine or any(content != "music" for _, content in mine):
            entries.append(("video", source.name, source.url))
        for url, content in mine:
            if content == "music":
                entries.append(("music", source.name if url == source.url else media.title_of(url), url))
    return entries


def _live_entries(plan):
    """_source_entries with the login that opens each one."""
    logins = {url: (owner.username, owner.password) for owner, url, _ in plan.bindings}
    logins.update((s.url, (s.username, s.password)) for s in plan.profile.sources)
    return [entry + logins[entry[2]] for entry in _source_entries(plan)]


def _merge(port, name, merge, entries):
    """Merge into a userdata file. A file Kodi cannot read either is set aside, not destroyed."""
    data = port.read_userdata(name)
    try:
        return merge(data, entries)
    except xmlstore.BadXml:
        port.write_userdata(name + ".lantern-backup", data)
        return merge(None, entries)


def reassert(plan, port):
    """Kodi rewrites sources.xml and passwords.xml from memory when the user edits a source. Put our entries back."""
    changed = False
    for name, merge, entries in (
            ("passwords.xml", xmlstore.merge_passwords,
             [(s.url, s.username, s.password) for s in plan.profile.sources]),
            ("sources.xml", xmlstore.merge_sources, _source_entries(plan))):
        data = _merge(port, name, merge, entries)
        if data is not None:
            port.write_userdata(name, data)
            changed = True
    return changed


def apply_plan(plan, port):
    undo, bound = [], []
    try:
        for name in ("passwords.xml", "sources.xml"):
            before = port.read_userdata(name)
            undo.append(lambda name=name, before=before: port.write_userdata(name, before))
        changed = reassert(plan, port)
        for _, url, content in plan.bindings:
            if content == "music":
                continue
            before = port.get_content(url)
            if before is not None and before["content"] == content:
                continue
            undo.append(lambda url=url, before=before: port.restore_content(url, before))
            port.set_content(url, content)
            bound.append((url, content))
            changed = True
        for key, value in plan.profile.settings.items():
            before = port.get_setting(key)
            if before == value:
                continue
            undo.append(lambda key=key, before=before: port.set_setting(key, before))
            port.set_setting(key, value)
            changed = True
    except Exception as err:
        failed = 0
        for step in reversed(undo):
            try:
                step()
            except Exception:
                failed += 1
        note = " (%d changes could not be undone)" % failed if failed else ""
        raise ApplyError("%s: %s%s" % ("setup failed" if failed else "nothing was changed", type(err).__name__, note)) from err
    registered = port.register_sources(_live_entries(plan))
    # Asking Kodi to open a folder cannot tell an empty one from a refused one, so only ask when it was not told the logins.
    live = registered or all(port.credentials_live(s.url, s.username, s.password) for s in plan.profile.sources)
    folders = tuple(dict.fromkeys(("music" if content == "music" else "video", url) for _, url, content in plan.bindings))
    return Result(changed, folders, tuple(bound), not live, port.sources_visible([e[2] for e in _source_entries(plan)]), registered)

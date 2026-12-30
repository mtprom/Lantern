"""Look for media servers on the local network. Bounded in time, cancellable, standard library only."""
import queue
import re
import socket
import threading
import time
from collections import namedtuple
from urllib.parse import unquote

from .. import netcheck, profile
from ..media import by_name
from . import mdns, netbios, nfs, scan

TYPES = {"_smb._tcp.local": "smb", "_nfs._tcp.local": "nfs", "_webdav._tcp.local": "dav", "_webdavs._tcp.local": "davs"}
IGNORED = re.compile(r"\A(ipc|admin|print|homes?|fax|netlogon|sysvol|users?|web|docker|time ?machine|backups?)\b|\$\Z", re.I)
WORKERS = 6

# login: True if the server asks for one. name: what to call the source. An SMB server that hides its shares until it
# gets a login has a url that ends after the host. host: the name the server goes by, if known; see stable_url.
Found = namedtuple("Found", "name server url login host")


def rank(found):
    """Folders that look like media first, servers that need a login last."""
    return (found.login, by_name(found.name) is None, found.server.lower(), found.name.lower())


def stable_url(found):
    """The URL with the server's name in place of its address, if the system resolver agrees that they are the same.

    A name survives a change of address, but many TVs cannot resolve local names. The resolver can block for seconds
    and cannot be interrupted, so this is asked once, for the folder the user picked, and not during the search.
    """
    if not found.host or not found.url.startswith(("smb:", "nfs:", "dav:")):
        return found.url
    parts, answer = profile.split_url(found.url), []

    def look():
        for name in dict.fromkeys((found.host.rstrip("."), found.host.split(".")[0])):
            try:
                if socket.gethostbyname(name) == parts.host:
                    answer.append(name)
                    return
            except (OSError, UnicodeError):
                pass
    thread = threading.Thread(target=look, daemon=True, name="lantern-resolve")
    thread.start()
    thread.join(1.5)
    if not answer:
        return found.url
    url = found.url.replace("://" + parts.host, "://" + answer[0].lower(), 1)
    return url if url.count("/") == 3 else _url(url) or found.url


def _url(text):
    try:
        return profile.normalise_url(text)
    except profile.ProfileError:
        return None


class Discovery:
    """list_shares(url) -> names of the shared folders of an SMB server; Kodi's file layer does this on the TV."""

    def __init__(self, address, list_shares, on_found, stop=lambda: False, seconds=20.0, neighbours=scan.neighbours,
                 mdns_target=mdns.GROUP):
        self.address, self.list_shares, self.on_found = address, list_shares, on_found
        self._outer_stop, self._end = stop, time.monotonic() + seconds
        self._neighbours, self._mdns_target = neighbours, mdns_target
        self._work, self._lock = queue.Queue(), threading.Lock()
        self._seen_hosts, self._seen_urls = set(), set()
        self._cancel = threading.Event()

    def cancel(self):
        self._cancel.set()

    def stopped(self):
        return self._cancel.is_set() or self._outer_stop() or time.monotonic() > self._end

    def run(self):
        """Blocks until finished, cancelled or out of time."""
        workers = [threading.Thread(target=self._worker, daemon=True) for _ in range(WORKERS)]
        finders = [threading.Thread(target=f, daemon=True) for f in (self._browse, self._scan)]
        for thread in workers + finders:
            thread.start()
        for thread in finders:
            while thread.is_alive() and not self.stopped():
                thread.join(0.1)
        while self._work.unfinished_tasks and not self.stopped():
            time.sleep(0.05)
        self.cancel()  # a worker stuck in a system call is a daemon thread and its late answer is dropped

    def _browse(self):
        try:
            services = mdns.browse(tuple(TYPES), self.address, 3.0, self.stopped, self._mdns_target)
        except OSError:
            return
        for service in services:
            self._add(TYPES[service.type], service.address, service.port, service.host, service.text, service.instance)

    def _scan(self):
        ports = {445: "smb", 2049: "nfs"}
        targets = [(host, port) for port in ports for host in self._neighbours(self.address)]
        for host, port in scan.open_ports(targets, stop=self.stopped):
            self._add(ports[port], host, port)

    def _add(self, scheme, address, port, host=None, text=None, instance=None):
        job = (scheme, address, port, host, text or {}, instance)
        key = job[:3] + (job[4].get("path"),)  # one WebDAV server can announce several folders
        with self._lock:
            if key in self._seen_hosts:
                return
            self._seen_hosts.add(key)
        self._work.put(job)

    def _worker(self):
        while not self.stopped():
            try:
                job = self._work.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                self._inspect(*job)
            except Exception:  # one odd server must not end the search
                pass
            finally:
                self._work.task_done()

    def _report(self, name, server, url, login, host):
        url = url and str(url)
        with self._lock:
            if not url or url in self._seen_urls or self.stopped():
                return
            self._seen_urls.add(url)
        self.on_found(Found(name, server, url, login, host))

    def _inspect(self, scheme, address, port, host, text, instance):
        host = host or (netbios.host_name(address) if scheme == "smb" else None)
        base = address
        label = (host or "").split(".")[0] or address
        suffix = "" if port in (None, netcheck.PORTS[scheme]) else ":%d" % port
        if scheme == "smb":
            server = "smb://%s%s/" % (base, suffix)
            shares = self.list_shares(server)
            for share in shares:
                if not IGNORED.search(share):
                    self._report(share, label, _url(server + share), False, host)
            if not shares and _url(server + "x"):
                self._report(label, label, server, True, host)
        elif scheme == "nfs":
            for folder in nfs.exports(address):
                name = folder.rstrip("/").rsplit("/", 1)[-1]
                self._report(name, label, _url("nfs://%s%s%s" % (base, suffix, folder)), False, host)
        else:
            path = "/" + unquote(text.get("path", "")).strip("/")
            url = _url("%s://%s%s%s" % (scheme, base, suffix, path))
            if url:
                status = netcheck.http_status(url, timeout=3.0)
                if status in (401, 403) or isinstance(status, int) and 200 <= status < 300:
                    self._report(instance or label, label, url, status in (401, 403), host)

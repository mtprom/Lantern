import base64
import os
import re
import shutil
import signal
import subprocess
from pathlib import Path
from urllib.parse import quote
from xml.sax.saxutils import escape

import pytest

from harness import kodi as kodi_module
from harness import lan as lan_module
from harness import media, nfs, smb, tmdb
from harness.util import REPO
from harness.webserver import MediaWebServer

__all__ = ["PASSWORD", "USERNAME"]
HERE = Path(__file__).parent
TEST_LIMIT = 90  # seconds, a backstop; tests should stay under 60
USERNAME = "viewer"
PASSWORD = "s3cr3t:p@ss/w%rd&é"  # characters that break naive URL building and escaping


def pytest_configure(config):
    config.addinivalue_line("markers", "integration: needs a real Kodi")
    config.addinivalue_line("markers", "addon: needs service.lantern.setup")


def pytest_collection_modifyitems(items):
    missing = [t for t in ("Xvfb", "xdotool", "ffmpeg", "openssl") if not shutil.which(t)]
    reason = f"not installed: {', '.join(missing)}" if missing else lan_module.unavailable()
    if not os.access(kodi_module.BINARY, os.X_OK):
        reason = "LANTERN_KODI_BINARY must name a Kodi 22 binary with our patches, see docs/TESTING.md"
    has_addon = (REPO / "addons" / kodi_module.ADDON / "addon.xml").exists()
    for item in items:
        if HERE not in item.path.parents:
            continue
        item.add_marker("integration")
        if reason:
            item.add_marker(pytest.mark.skip(reason=reason))
        elif item.get_closest_marker("addon") and not has_addon:
            item.add_marker(pytest.mark.skip(reason=f"{kodi_module.ADDON} is not in the tree"))


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    if report.failed:
        item.failed = True


@pytest.fixture(autouse=True)
def time_limit():
    def expired(*_):
        raise TimeoutError(f"test exceeded {TEST_LIMIT}s")

    previous = signal.signal(signal.SIGALRM, expired)
    signal.alarm(TEST_LIMIT)
    yield
    signal.alarm(0)
    signal.signal(signal.SIGALRM, previous)


def _save_artifacts(node, instances):
    base = Path(os.environ.get("LANTERN_ARTIFACTS", HERE / ".artifacts"))
    target = base / re.sub(r"[^\w.-]+", "_", node.name)
    shutil.rmtree(target, ignore_errors=True)
    target.mkdir(parents=True)
    for index, instance in enumerate(instances):
        try:
            instance.screenshot(target / f"{index}-screen.png")
        except (subprocess.SubprocessError, OSError) as error:
            (target / f"{index}-screen.txt").write_text(f"no screenshot: {error}")
        userdata = instance.data / "userdata"
        for path in (instance.log_path, instance.work / "kodi.stdout", instance.work / "crash.log", userdata / "sources.xml",
                     instance.addon_data / "state.json"):
            if path.exists():
                shutil.copy(path, target / f"{index}-{path.name}")
    print(f"artifacts: {target}")


def leaked_passwords(text):
    """Forms of the test password that appear in text."""
    forms = {
        "plain": PASSWORD,
        "percent-encoded": quote(PASSWORD, safe=""),
        "lower-case percent-encoded": re.sub("%..", lambda m: m.group().lower(), quote(PASSWORD, safe="")),
        "XML": escape(PASSWORD),
        "JSON": PASSWORD.replace("é", "\\u00e9"),
        "basic auth": base64.b64encode(f"{USERNAME}:{PASSWORD}".encode()).decode(),
    }
    return [name for name, form in forms.items() if form in text]


@pytest.fixture
def lan():
    network = lan_module.Lan()
    yield network
    network.close()


@pytest.fixture
def make_kodi(tmp_path, lan, request):
    """Factory: make_kodi(baked_profile=None, with_addon=True, debug_log=True) -> stopped Kodi."""
    instances = []

    def make(baked_profile=None, with_addon=True, debug_log=True):
        work = tmp_path / f"kodi{len(instances)}"
        root = kodi_module.build_asset_root(work / "root", with_addon, baked_profile)
        instances.append(kodi_module.Kodi(work, root, lan, debug_log=debug_log))
        return instances[-1]

    yield make
    signal.alarm(0)  # the time limit is for the test itself
    # Checked after every test, whatever it was about.
    problems = []
    for instance in instances:
        problems += [f"password in the log ({form})" for form in leaked_passwords(instance.all_logs())]
        problems += instance.python_errors()
        problems += filter(None, [instance.crash_report()])
    try:
        if problems or getattr(request.node, "failed", False):
            _save_artifacts(request.node, instances)
    finally:
        for instance in instances:
            instance.close()
    assert not problems, "\n".join(problems)


@pytest.fixture
def count_presses(record_property):
    """Record how many remote key presses and restarts a path took; the totals are listed after the run."""

    def record(path, kodi):
        record_property("presses", f"{len(kodi.presses):7} {kodi.restarts:8}  {path}")
        return len(kodi.presses)

    return record


def pytest_terminal_summary(terminalreporter):
    rows = {value for report in terminalreporter.stats.get("passed", [])
            for name, value in getattr(report, "user_properties", []) if name == "presses"}
    if rows:
        terminalreporter.section("key presses from first start to playing video")
        terminalreporter.write_line("presses restarts  path")
        for row in sorted(rows):
            terminalreporter.write_line(row)


@pytest.fixture(scope="session")
def library():
    return media.library()


@pytest.fixture
def servers(library, lan, tmp_path):
    """Starts media servers on request: servers(kind, **options). Kinds: http, dav, smb, nfs.

    dav and smb want USERNAME and PASSWORD unless open=True.
    """
    running = []

    def start(kind, open=False, root=library):
        last = 10 + len(running)
        login = {} if open or kind in ("http", "nfs") else {"username": USERNAME, "password": PASSWORD}
        if kind in ("http", "dav"):
            server = MediaWebServer(root, lan.add_address(last), dav=kind == "dav", **login)
        elif kind == "smb":
            if not smb.available():
                pytest.skip("samba is not installed")
            server = smb.SambaServer(root, tmp_path / f"smb{last}", lan.add_address(last), **login)
        else:
            if nfs.unavailable():
                pytest.skip(nfs.unavailable())
            server = nfs.GaneshaServer(root, tmp_path / f"nfs{last}", lan, last)
        running.append(server)
        return server

    yield start
    for server in running:
        server.stop()


@pytest.fixture
def film_database(lan, tmp_path):
    """Starts a fake TMDB; film_database(kodi) makes that Kodi trust it. Its name resolves for every Kodi started after make_kodi."""
    folder = tmp_path / "tmdb"
    folder.mkdir()
    address = lan.add_address(40)
    lan.names[tmdb.HOST] = address
    running = []

    def start(kodi):
        kodi.environment["SSL_CERT_FILE"] = str(folder / "authority.pem")
        running.append(tmdb.FakeTmdb(address, folder))
        return running[-1]

    yield start
    for server in running:
        server.stop()

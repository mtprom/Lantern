"""The "Getting ready" page that stands in for the empty home screen until the setup screen opens."""
import time

import pytest

from harness.kodi import ADDON
from harness.profiles import profile
from harness.screen import react, setup_screen, wait_mode
from harness.util import wait_until

pytestmark = pytest.mark.addon
PAGE = "Startup.xml"


def windows(kodi):
    """Names of the windows opened since the last start, in order."""
    lines = (line.split("Window Init (")[1].split(")")[0] for line in kodi.log().splitlines() if "Window Init (" in line)
    return [name.rsplit("/", 1)[-1] for name in lines if "Dialog" not in name and name]


def change(kodi, path, old, new):
    file = kodi.root / path
    text = file.read_text()
    assert old in text
    file.write_text(text.replace(old, new))


def slow_python(kodi, seconds):
    change(kodi, f"addons/{ADDON}/service.py", "import os\n", f"import os, time\ntime.sleep({seconds})\n")


def broken_service(kodi):
    change(kodi, f"addons/{ADDON}/service.py", "    service.main()", "    pass")


def on_page(kodi):
    return wait_until(lambda: kodi.condition("Window.IsActive(startup)") and kodi.condition("System.HasAlarm(lantern_fallback)"),
                      20, "the start page")


def at_home(kodi):
    return kodi.condition("Window.IsActive(home)")


def test_no_empty_home_before_the_setup_screen(make_kodi, tmp_path):
    kodi = make_kodi()
    slow_python(kodi, 6)
    kodi.start()
    on_page(kodi)
    kodi.screenshot(tmp_path / "page.png")
    wait_mode(kodi, "setup")
    assert windows(kodi) == [PAGE, "lantern-setup.xml"]
    assert not kodi.condition("System.HasAlarm(lantern_fallback)")
    react(kodi, "BackSpace")
    wait_until(lambda: at_home(kodi), 10, "home after leaving setup")
    assert not kodi.condition("System.HasAlarm(lantern_fallback)")
    kodi.quit()
    kodi.start()
    wait_until(lambda: at_home(kodi), 10, "home")
    time.sleep(8)
    assert windows(kodi) == [PAGE, "Home.xml"]
    assert "lantern_fallback" not in kodi.log().replace("CancelAlarm(lantern_fallback", "")


def test_back_leaves_the_page_and_setup_still_opens(make_kodi):
    kodi = make_kodi()
    slow_python(kodi, 10)
    kodi.start()
    on_page(kodi)
    kodi.press("BackSpace")
    wait_until(lambda: at_home(kodi), 3, "home")
    kodi.press("BackSpace")
    assert at_home(kodi)
    wait_mode(kodi, "setup")


@pytest.mark.parametrize("way", ["back", "timeout"])
def test_broken_service_never_traps_anyone(make_kodi, way):
    kodi = make_kodi()
    broken_service(kodi)
    change(kodi, "addons/skin.estuary/xml/Startup.xml", "06:00", "00:08" if way == "timeout" else "06:00")
    kodi.start()
    on_page(kodi)
    if way == "back":
        kodi.press("BackSpace")
    wait_until(lambda: at_home(kodi), 15, "home")
    kodi.quit()
    kodi.start()
    wait_until(lambda: at_home(kodi), 5, "home at once the second time")


def test_the_page_returns_when_setup_was_cut_short(make_kodi):
    kodi = make_kodi()
    kodi.start()
    wait_mode(kodi, "setup")
    kodi.kill()
    slow_python(kodi, 4)
    kodi.start()
    on_page(kodi)
    wait_mode(kodi, "setup")
    assert windows(kodi) == [PAGE, "lantern-setup.xml"]


def test_existing_sources_pass_the_page_by_themselves(make_kodi, lan):
    kodi = make_kodi()
    (kodi.data / "userdata" / "sources.xml").write_text(
        "<sources><video><source><name>Mine</name>"
        f"<path pathversion='1'>nfs://{lan.address(99)}/mine/</path></source></video></sources>")
    kodi.start()
    wait_until(lambda: at_home(kodi), 10, "home")
    time.sleep(2)
    assert setup_screen(kodi)["mode"] == ""


def test_waiting_profile_replaces_the_page(make_kodi, servers):
    kodi = make_kodi()
    kodi.drop_in_inbox(profile(servers("http")))
    kodi.start()
    wait_mode(kodi, "progress", "ready")
    assert "Home.xml" not in windows(kodi)

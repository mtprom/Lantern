import xml.etree.ElementTree as ET

import pytest

from lanternlib import config, package

A = package.A
VALUES = {"APP_NAME": "Lantern", "APP_NAME_LC": "kodi", "APP_PACKAGE": "app.lantern.tv"}


def test_java_package_differs_between_code_and_strings():
    source = '''package @APP_PACKAGE@;
import @APP_PACKAGE@.util.Storage;
String a = "content://@APP_PACKAGE@.media/\\"x@APP_PACKAGE@"; i.setClass(this, @APP_PACKAGE@.Main.class);
System.loadLibrary("@APP_NAME_LC@"); @Override void f() {}
'''
    assert package.expand_java(source, VALUES, "org.xbmc.kodi") == '''package org.xbmc.kodi;
import org.xbmc.kodi.util.Storage;
String a = "content://app.lantern.tv.media/\\"xapp.lantern.tv"; i.setClass(this, org.xbmc.kodi.Main.class);
System.loadLibrary("kodi"); @Override void f() {}
'''


def test_unknown_template_variable_is_an_error():
    with pytest.raises(config.LanternError, match="@NEW_THING@"):
        package.expand("x @NEW_THING@", VALUES)


@pytest.mark.parametrize("name,full", [
    (".Main", "org.xbmc.kodi.Main"), ("Main", "org.xbmc.kodi.Main"),
    ("androidx.a.B", "androidx.a.B"), (".content.P", "org.xbmc.kodi.content.P")])
def test_absolute_class(name, full):
    assert package.absolute_class(name, "org.xbmc.kodi") == full


KODI = f'''<manifest xmlns:android="{package.ANDROID_NS}">
<uses-permission android:name="android.permission.INTERNET"/>
<application><activity android:name=".Splash"/>
<provider android:name="androidx.startup.InitializationProvider"><meta-data android:name="a"/></provider>
</application></manifest>'''
LIBRARY = f'''<manifest xmlns:android="{package.ANDROID_NS}" xmlns:tools="{package.TOOLS_NS}" package="androidx.x">
<uses-sdk android:minSdkVersion="21"/>
<uses-permission android:name="android.permission.INTERNET"/>
<permission android:name="${{applicationId}}.DYNAMIC"/>
<application android:appComponentFactory="androidx.core.app.CoreComponentFactory" tools:x="y">
<provider android:name="androidx.startup.InitializationProvider" tools:node="merge"
 android:authorities="${{applicationId}}.startup"><meta-data android:name="b"/></provider>
</application></manifest>'''


def test_manifest_merge():
    root = ET.fromstring(package.merge_manifests(KODI, [LIBRARY], "app.lantern.tv", "org.xbmc.kodi"))
    app = root.find("application")
    assert root.get("package") == "app.lantern.tv"
    assert app.find("activity").get(A + "name") == "org.xbmc.kodi.Splash"
    assert app.get(A + "appComponentFactory") == "androidx.core.app.CoreComponentFactory"
    assert len(root.findall("uses-permission")) == 1
    assert root.find("permission").get(A + "name") == "app.lantern.tv.DYNAMIC"
    providers = app.findall("provider")
    assert [m.get(A + "name") for m in providers[0]] == ["a", "b"] and len(providers) == 1
    assert root.find("uses-sdk") is None
    assert not any("tools" in key for e in root.iter() for key in e.attrib)


def test_stage_needs_a_matching_native_build(tmp_path):
    cfg = config.load()
    with pytest.raises(config.LanternError, match="no staged assets"):
        package.stage(cfg, {"arm64-v8a": tmp_path}, tmp_path / "x.apk")
    (tmp_path / "assets/system").mkdir(parents=True)
    (tmp_path / "assets/system/addon-manifest.xml").write_text("<addons>\n</addons>\n")
    (tmp_path / "lib/arm64-v8a").mkdir(parents=True)
    (tmp_path / "lib/arm64-v8a/libkodi.so").write_bytes(b"\x7fELF org.xbmc.kodi")
    with pytest.raises(config.LanternError, match="APP_PACKAGE"):
        package.stage(cfg, {"arm64-v8a": tmp_path}, tmp_path / "x.apk")

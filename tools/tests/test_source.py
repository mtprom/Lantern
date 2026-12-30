import pytest

from lanternlib import config, maven, source, tree

VERSION = "APP_NAME Kodi\nCOMPANY_NAME K\nDEV_NAME T\nVERSION_MAJOR 22\nAPP_PACKAGE org.xbmc.kodi\n"


def test_branded_version():
    out = config.parse_version_txt(source.branded_version(VERSION, config.load()))
    assert (out["APP_NAME"], out["APP_PACKAGE"], out["VERSION_MAJOR"]) == (
        "Lantern", "app.lantern.tv", "22")
    with pytest.raises(config.LanternError):
        source.branded_version("APP_NAME Kodi\n", config.load())


def test_plan_order_and_flags(tmp_path):
    plan = source.Plan(config.load(), "armeabi-v7a", tmp_path, 3)
    steps = {name: command for name, _, command in plan.steps()}
    assert list(steps) == ["bootstrap", "configure", "depends", "binary-addons", "cmake",
                           "compile", "stage"]
    assert "--host=arm-linux-androideabi" in steps["configure"]
    assert steps["compile"] == ["make", "-j3"]


def test_unknown_abi(tmp_path):
    with pytest.raises(config.LanternError):
        source.Plan(config.load(), "mips", tmp_path, 1)


def test_series_numbers_are_unique():
    numbers = [p.name[:4] for p in tree.patches()]
    assert numbers and len(numbers) == len(set(numbers))


def test_patched_paths_include_native_files(tmp_path):
    patch = tmp_path / "0001-x.patch"
    patch.write_text("diff --git a/xbmc/a.cpp b/xbmc/a.cpp\n--- a/xbmc/a.cpp\n+++ b/xbmc/a.cpp\n"
                     "@@ -1 +1 @@\n-a\n+b\n")
    assert tree.patched_paths([patch]) == {"xbmc/a.cpp"}


def test_maven_versions():
    ordered = ["1.0.0-alpha01", "1.0.0-beta02", "1.0.0", "1.0.1", "1.10.0", "2.1.20"]
    assert sorted(ordered[::-1], key=maven.version_key) == ordered


def test_pom_parsing():
    packaging, deps = maven.parse_pom("""<project xmlns="http://maven.apache.org/POM/4.0.0">
      <parent><groupId>g</groupId><version>3</version></parent>
      <packaging>aar</packaging><properties><v>1.2</v></properties>
      <dependencyManagement><dependencies><dependency><groupId>g</groupId><artifactId>m</artifactId>
        <version>9</version></dependency></dependencies></dependencyManagement>
      <dependencies>
        <dependency><groupId>${project.groupId}</groupId><artifactId>a</artifactId><version>[${v}]</version></dependency>
        <dependency><groupId>g</groupId><artifactId>m</artifactId><scope>runtime</scope></dependency>
        <dependency><groupId>g</groupId><artifactId>t</artifactId><version>1</version><scope>test</scope></dependency>
      </dependencies></project>""")
    assert packaging == "aar" and deps == [("g", "a", "1.2"), ("g", "m", "9")]


def test_lock_matches_config():
    import json
    lock = json.loads(maven.LOCK.read_text())
    assert lock["roots"] == config.load()["android"]["java_deps"]
    assert all(len(a["sha256"]) == 64 and a["repo"] in maven.REPOS for a in lock["artifacts"])

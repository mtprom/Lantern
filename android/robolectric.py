"""Downloads Robolectric and the Android frameworks it runs, and prints the class path.

    PYTHONPATH=tools python3 android/robolectric.py FRAMEWORK_DIR [--update]

Everything is pinned in android/robolectric.lock.json. --update resolves it again.
"""

import json
import sys
import time
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

from lanternlib import maven
from lanternlib.config import cache_dir, sha256_file
from lanternlib.fetch import _download, fetch

LOCK = Path(__file__).with_name("robolectric.lock.json")
ROOTS = ["org.robolectric:robolectric:4.18.1", "org.robolectric:shadows-framework:4.18.1",
         # Robolectric names this one in a BOM, which the resolver does not read
         "org.bouncycastle:bcprov-jdk18on:1.86", "junit:junit:4.13.2"]
FRAMEWORKS = {24: "7.0.0_r1-robolectric-r1-i7", 31: "12-robolectric-7732740-i7",
              34: "14-robolectric-10818077-i7", 37: "17-robolectric-16653203-i7"}


def framework_path(version):
    return maven._path("org.robolectric", "android-all-instrumented", version, "jar")


def with_parents(parse):
    """The shared resolver ignores parent POMs, but Guava keeps its versions there."""
    def parse_pom(text):
        root = maven._strip(ET.fromstring(text))
        parent = root.find("parent")
        while parent is not None:
            where = [parent.findtext(t).strip() for t in ("groupId", "artifactId", "version")]
            above = maven._strip(ET.fromstring(maven._get_text(maven._path(*where, "pom"))[1]))
            for tag in ("properties", "dependencyManagement/dependencies"):
                target = root
                for step in tag.split("/"):
                    found = target.find(step)
                    target = found if found is not None else ET.SubElement(target, step)
                have = {p.tag for p in target} if tag == "properties" else set()
                target.extend(p for p in above.findall(tag + "/*") if p.tag not in have)
            parent = above.find("parent")
        return parse(ET.tostring(root, "unicode"))
    return parse_pom


def patient(get_text):
    """Maven Central turns away more than a few requests a second. Remembers what it has got."""
    cache = cache_dir() / "poms"
    cache.mkdir(exist_ok=True)

    def get(path):
        local = cache / path.replace("/", "_")
        if not local.exists():
            time.sleep(4)
            repo, text = get_text(path)
            local.write_text(repo + "\n" + text, "utf-8")
        return tuple(local.read_text("utf-8").split("\n", 1))
    return get


def update():
    maven._get_text = patient(maven._get_text)
    maven.parse_pom = with_parents(maven.parse_pom)
    paths = []
    for group, artifact, version, repo, packaging in maven.resolve(ROOTS):
        if packaging != "pom":
            ext = "aar" if packaging == "aar" else "jar"
            paths.append((repo, maven._path(group, artifact, version, ext)))
    paths += [(maven.REPOS[1], framework_path(v)) for v in FRAMEWORKS.values()]
    entries = []
    for repo, path in paths:
        local = cache_dir() / "robolectric" / path.rsplit("/", 1)[-1]
        local.parent.mkdir(exist_ok=True)
        if not local.exists():
            time.sleep(4)
            part = local.with_name(local.name + ".part")
            _download(f"{repo}/{path}", part, None)
            part.replace(local)
        entries.append({"repo": repo, "path": path, "sha256": sha256_file(local)})
    LOCK.write_text(json.dumps({"roots": ROOTS, "artifacts": entries}, indent=2) + "\n", "utf-8")


def main():
    if "--update" in sys.argv:
        update()
    frameworks = Path(sys.argv[1])
    frameworks.mkdir(exist_ok=True)
    for entry in json.loads(LOCK.read_text("utf-8"))["artifacts"]:
        name = entry["path"].rsplit("/", 1)[-1]
        local = fetch([f"{entry['repo']}/{entry['path']}"], entry["sha256"],
                      cache_dir() / "robolectric" / name, log=lambda *a: print(*a, file=sys.stderr))
        if name.startswith("android-all-"):
            (frameworks / name).symlink_to(local)
        else:
            if local.suffix == ".aar":
                jar = frameworks / (local.stem + ".jar")
                jar.write_bytes(zipfile.ZipFile(local).read("classes.jar"))
                local = jar
            print(local)


main()

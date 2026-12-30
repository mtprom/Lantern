"""Expands Kodi's Android templates the way cmake/scripts/android/Install.cmake does.

    expand.py KODI_CHECKOUT OUTPUT DISTRO_JSON

Fails if a template is missing from the list in Install.cmake, since such a file is left out of a
real build without any message.
"""

import json
import re
import sys
from pathlib import Path


def main():
    kodi, out = Path(sys.argv[1]), Path(sys.argv[2])
    app = json.loads(Path(sys.argv[3]).read_text("utf-8"))
    source = kodi / "tools/android/packaging/xbmc"
    version = dict(line.split(" ", 1) for line in
                   (kodi / "version.txt").read_text("utf-8").splitlines() if " " in line)
    major, minor, patch = (int(x) for x in version["VERSION_CODE"].split("."))
    values = {
        "APP_NAME": app["app"]["name"],
        "APP_NAME_LC": "kodi",  # fixed by patch 0001
        "APP_PACKAGE": app["app"]["id"],
        "APP_VERSION": f"{version['VERSION_MAJOR']}.{version['VERSION_MINOR']}",
        "APP_VERSION_CODE_ANDROID": str((major * 100 + minor) * 1000 + patch),
        "TARGET_SDK": str(app["android"]["target_sdk"]),
        "TARGET_MINSDK": str(app["android"]["min_sdk"]),
        "NDKROOT": "", "NDKVERSION": "",
    }

    cmake = (kodi / "cmake/scripts/android/Install.cmake").read_text("utf-8")
    listed = set(re.search(r"set\(package_files (.*?)\)", cmake, re.S).group(1).split())
    present = {str(p.relative_to(source))[:-3] for p in source.rglob("*.in")}
    if listed != present:
        sys.exit("Install.cmake and the templates differ: "
                 f"only listed {sorted(listed - present)}, only present {sorted(present - listed)}")

    for name in sorted(listed):
        text = (source / (name + ".in")).read_text("utf-8")
        text = re.sub(r"@([A-Z_]+)@", lambda m: values[m.group(1)], text)
        if name.startswith("src/"):
            target = out / "java" / values["APP_PACKAGE"].replace(".", "/") / name[4:]
        else:
            target = out / name
        target.parent.mkdir(parents=True, exist_ok=True)
        # aapt2 reads the package from here, Gradle from build.gradle
        if name == "AndroidManifest.xml":
            text = text.replace("<manifest ", f'<manifest package="{values["APP_PACKAGE"]}" ', 1)
        target.write_text(text, "utf-8")
    print(f"{len(listed)} files")


main()

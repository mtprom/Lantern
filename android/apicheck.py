"""A small stand-in for lint's NewApi check, which needs Gradle.

    apicheck.py API_VERSIONS_XML MIN_SDK CLASSES ALLOWED

Lists calls to platform methods, fields and classes added after MIN_SDK. It does not understand
version checks, so calls that are guarded by one are listed in ALLOWED.
"""

import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path


def main():
    xml, minimum, classes, allowed = sys.argv[1:]
    minimum = int(minimum)

    since, members, parents = {}, {}, {}
    for cls in ET.parse(xml).getroot().iter("class"):
        name = cls.get("name")
        since[name] = int(cls.get("since", "1").split(".")[0])
        parents[name] = [p.get("name") for p in cls if p.tag in ("extends", "implements")]
        for member in cls:
            if member.tag in ("method", "field"):
                members[name, member.get("name")] = int(
                    member.get("since", str(since[name])).split(".")[0])

    def level(cls, member):
        """The level from which the member can be reached through this class."""
        found = [members[cls, member]] if (cls, member) in members else []
        found += [lv for lv in (level(p, member) for p in parents.get(cls, [])) if lv]
        return max(min(found), since[cls]) if found else None

    ok = {line.split("#")[0].strip() for line in Path(allowed).read_text("utf-8").splitlines()}
    files = sorted(str(p) for p in Path(classes).rglob("*.class"))
    text = subprocess.run(["javap", "-c", "-p", *files], capture_output=True, text=True,
                          check=True).stdout
    # Calls on our own classes may lead to a platform class they extend
    for name, extended in re.findall(r"class ([\w.$]+) extends ([\w.$]+)", text):
        name = name.replace(".", "/")
        since[name], parents[name] = 1, [extended.replace(".", "/")]
    used, owner = set(), None
    problems = {}
    for line in text.splitlines():
        header = re.match(r"(?:\w+ )*(?:class|interface|enum) ([\w.$]+)", line)
        if header:
            owner = header.group(1)
        call = re.search(r"// (?:Interface)?(Method|Field) (?:([\w/$]+)\.)?(\"?[\w<>$]+\"?):(\S+)",
                         line)
        if not call:
            continue
        kind, cls, name, signature = call.groups()
        cls = cls or owner.replace(".", "/")  # javap leaves out the class itself
        name = name.strip('"') + (signature if kind == "Method" else "")
        if cls not in since:
            continue
        found = level(cls, name)
        if found is None:
            # Methods of java.lang.Object are not repeated for each class
            found = since[cls]
        if found > minimum:
            key = f"{owner.split('$')[0].rsplit('.', 1)[-1]} {cls}.{name}"
            used.add(key)
            if key not in ok:
                problems[key] = found
    for key, found in sorted(problems.items()):
        print(f"needs API {found}: {key}")
    if problems:
        sys.exit(1)
    unused = {o for o in ok if o} - used
    if unused:
        sys.exit("no longer used, remove from the list: " + ", ".join(sorted(unused)))
    print(f"{len(files)} classes, {len(used)} guarded calls")


main()

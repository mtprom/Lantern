"""Resolves the few Java libraries Kodi's Android layer needs and pins them in a lock file.

`resolve` is only used by `lantern deps`. A build reads the lock and never resolves.
"""

import json
import re
import urllib.error
import xml.etree.ElementTree as ET

from .config import DISTRO, LanternError, cache_dir, sha256_file
from .fetch import _download, fetch, open_url

REPOS = ("https://dl.google.com/android/maven2", "https://repo.maven.apache.org/maven2")
LOCK = DISTRO / "java-deps.lock.json"


def version_key(version):
    parts = []
    for piece in re.findall(r"\d+|[a-z]+", version.lower()):
        parts.append((1, int(piece), "") if piece.isdigit() else (0, 0, piece))
    return parts + [(0, 1, "")]  # 1.0 sorts after 1.0-alpha


def _strip(root):
    for element in root.iter():
        element.tag = element.tag.rsplit("}", 1)[-1]
    return root


def parse_pom(text):
    """Return (packaging, [(group, artifact, version)]) for compile and runtime scopes."""
    root = _strip(ET.fromstring(text))
    props = {p.tag: (p.text or "").strip() for p in root.findall("properties/*")}
    parent = root.find("parent")

    def own(tag):
        return root.findtext(tag) or (parent.findtext(tag) if parent is not None else None)

    props.update({"project.version": own("version"), "project.groupId": own("groupId")})

    def expand(value):
        value = (value or "").strip()
        value = re.sub(r"\$\{([^}]+)\}", lambda m: props.get(m.group(1)) or m.group(0), value)
        return value.strip("[]").split(",")[0]

    managed = {(expand(d.findtext("groupId")), expand(d.findtext("artifactId"))):
               expand(d.findtext("version"))
               for d in root.findall("dependencyManagement/dependencies/dependency")}
    deps = []
    for dep in root.findall("dependencies/dependency"):
        if (dep.findtext("scope") or "compile") not in ("compile", "runtime"):
            continue
        if dep.findtext("optional") == "true":
            continue
        group, artifact = expand(dep.findtext("groupId")), expand(dep.findtext("artifactId"))
        version = expand(dep.findtext("version")) or managed.get((group, artifact))
        if version:
            deps.append((group, artifact, version))
    return (root.findtext("packaging") or "jar").strip(), deps


def _path(group, artifact, version, ext):
    return f"{group.replace('.', '/')}/{artifact}/{version}/{artifact}-{version}.{ext}"


def _get_text(path):
    for repo in REPOS:
        try:
            with open_url(f"{repo}/{path}") as response:
                return repo, response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            if exc.code != 404:
                raise
    raise LanternError(f"not in any repository: {path}")


def resolve(roots):
    """Breadth first, highest version wins, as Gradle does without constraints."""
    chosen, poms = {}, {}
    queue = [tuple(root.split(":")) for root in roots]
    while queue:
        group, artifact, version = queue.pop(0)
        have = chosen.get((group, artifact))
        if have and version_key(have) >= version_key(version):
            continue
        chosen[group, artifact] = version
        repo, text = _get_text(_path(group, artifact, version, "pom"))
        poms[group, artifact, version] = (repo, *parse_pom(text))
        queue += poms[group, artifact, version][2]
    # Drop what only a superseded version asked for.
    keep, queue = set(), [tuple(root.split(":"))[:2] for root in roots]
    while queue:
        key = queue.pop()
        if key in keep:
            continue
        keep.add(key)
        queue += [d[:2] for d in poms[(*key, chosen[key])][2]]
    return [(g, a, chosen[g, a], *poms[g, a, chosen[g, a]][:2]) for g, a in sorted(keep)]


def write_lock(cfg, log=print):
    entries = []
    for group, artifact, version, repo, packaging in resolve(cfg["android"]["java_deps"]):
        if packaging == "pom" or f"{group}:{artifact}" in cfg["android"]["java_deps_superseded"]:
            continue
        ext = "aar" if packaging == "aar" else "jar"
        path = _path(group, artifact, version, ext)
        local = cache_dir() / "maven" / path.rsplit("/", 1)[-1]
        local.parent.mkdir(exist_ok=True)
        _download(f"{repo}/{path}", local, None)
        entries.append({"repo": repo, "path": path, "sha256": sha256_file(local)})
        log(f"{group}:{artifact}:{version} ({ext})")
    LOCK.write_text(json.dumps({"roots": cfg["android"]["java_deps"], "artifacts": entries},
                               indent=2) + "\n", "utf-8")
    return LOCK


def artifacts():
    return json.loads(LOCK.read_text("utf-8"))["artifacts"]


def locked(cfg, log=print):
    """Download the locked artifacts and return their local paths."""
    lock = json.loads(LOCK.read_text("utf-8"))
    if lock["roots"] != cfg["android"]["java_deps"]:
        raise LanternError("java-deps.lock.json is stale, run `lantern deps`")
    return [fetch([f"{a['repo']}/{a['path']}"], a["sha256"],
                  cache_dir() / "maven" / a["path"].rsplit("/", 1)[-1], log=log)
            for a in lock["artifacts"]]

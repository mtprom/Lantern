"""Inspects a finished APK from the outside. Shares no state with the code that built it."""

import re
import struct
import subprocess
import zipfile

from . import overlay, signing
from .config import DISTRO, LanternError, Sdk, run
from .package import BY_APP_ID
from .pngpix import same

OK, WARN, FAIL = "ok", "warn", "FAIL"
# First coordinates of the shapes in Kodi's launcher icon (res/drawable/ic_launcher_foreground.xml).
KODI_LOGO_PATH = "M61.6,96.1c0,-4.4"
SECRETS = [
    ("private key", re.compile(rb"-----BEGIN (?:RSA |EC |DSA |OPENSSH |ENCRYPTED )?PRIVATE KEY-----")),
    ("login in a URL", re.compile(rb"\b(?:smb|nfs|davs?|https?|ftps?|sftp)://[^\s/:@\"'<>{}%$\\]+:[^\s/@\"'<>{}%$\\]+@")),
    ("GitHub token", re.compile(rb"\bgh[pousr]_[A-Za-z0-9]{36}\b")),
    ("AWS key id", re.compile(rb"\bAKIA[0-9A-Z]{16}\b")),
    ("Google API key", re.compile(rb"\bAIza[0-9A-Za-z_\-]{35}\b")),
]
LAUNCHERS = ("android.intent.category.LAUNCHER", "android.intent.category.LEANBACK_LAUNCHER")


def parse_xmltree(text):
    """Parse `aapt2 dump xmltree` into nested (tag, attributes, children)."""
    root = ("", {}, [])
    stack = [(-1, root)]
    for line in text.splitlines():
        body = line.lstrip()
        depth = len(line) - len(body)
        if body.startswith("E: "):
            node = (body[3:].split(" ", 1)[0], {}, [])
            while stack[-1][0] >= depth:
                stack.pop()
            stack[-1][1][2].append(node)
            stack.append((depth, node))
        elif body.startswith("A: "):
            match = re.match(r"A: (?:\S*?/android:)?([\w.:\-]+?)(?:\(0x[0-9a-f]+\))?=(.*)", body)
            if match:
                name, value = match.groups()
                quoted = re.match(r'"((?:[^"\\]|\\.)*)"', value)
                stack[-1][1][1][name] = quoted.group(1) if quoted else value.split(" ")[0]
    return root[2][0]


def children(node, tag):
    return [c for c in node[2] if c[0] == tag]


def launcher_activities(application):
    found = {category: [] for category in LAUNCHERS}
    for tag in ("activity", "activity-alias"):
        for activity in children(application, tag):
            for intent in children(activity, "intent-filter"):
                actions = {a[1].get("name") for a in children(intent, "action")}
                for category in children(intent, "category"):
                    name = category[1].get("name")
                    if name in found and "android.intent.action.MAIN" in actions:
                        found[name].append(activity[1].get("targetActivity", activity[1]["name"]))
    return found


def dex_classes(data):
    """Class descriptors defined in a dex file."""
    if data[:4] != b"dex\n":
        raise LanternError("not a dex file")
    strings, = struct.unpack_from("<I", data, 60)
    types, = struct.unpack_from("<I", data, 68)
    count, start = struct.unpack_from("<II", data, 96)
    for index in range(count):
        type_index, = struct.unpack_from("<I", data, start + index * 32)
        string_index, = struct.unpack_from("<I", data, types + type_index * 4)
        at, = struct.unpack_from("<I", data, strings + string_index * 4)
        while data[at] & 0x80:
            at += 1
        yield data[at + 1:data.index(b"\0", at + 1)].decode("utf-8", "replace")


def elf_info(data):
    """(is 64 bit, smallest alignment of a LOAD segment, NEEDED library names)."""
    if data[:4] != b"\x7fELF":
        raise LanternError("not an ELF file")
    wide = data[4] == 2
    if wide:
        phoff, = struct.unpack_from("<Q", data, 32)
        size, count = struct.unpack_from("<HH", data, 54)
    else:
        phoff, = struct.unpack_from("<I", data, 28)
        size, count = struct.unpack_from("<HH", data, 42)
    loads, dynamic = [], None
    for index in range(count):
        at = phoff + index * size
        if wide:
            kind, _, offset, vaddr, _, filesz, _, align = struct.unpack_from("<IIQQQQQQ", data, at)
        else:
            kind, offset, vaddr, _, filesz, _, _, align = struct.unpack_from("<8I", data, at)
        if kind == 1:
            loads.append((vaddr, offset, filesz, align))
        elif kind == 2:
            dynamic = (offset, filesz)
    needed, table = [], None
    if dynamic:
        entry = struct.Struct("<qQ" if wide else "<iI")
        for at in range(dynamic[0], dynamic[0] + dynamic[1], entry.size):
            tag, value = entry.unpack_from(data, at)
            if tag == 0:
                break
            if tag == 1:
                needed.append(value)
            elif tag == 5:
                table = next(o + value - v for v, o, s, _ in loads if v <= value < v + s)
    names = [data[table + n:data.index(b"\0", table + n)].decode() for n in needed] if table else []
    return wide, min((a for *_, a in loads), default=0), names


def _contains(data, text):
    return text.encode("utf-8") in data or text.encode("utf-16-le") in data


def verify(cfg, apk, release=False, allow_credentials=False):
    """Return a list of (status, check, detail)."""
    sdk, out = Sdk(cfg), []
    app = cfg["app"]

    def check(name, good, detail="", bad=FAIL):
        out.append((OK if good else bad, name, detail))
        return good

    badging = run([sdk.tool("aapt2"), "dump", "badging", apk])
    package = re.search(r"^package: name='([^']*)' versionCode='(\d+)' versionName='([^']*)'",
                        badging, re.M)
    check("application id", package and package.group(1) == app["id"],
          " ".join(package.groups()) if package else "missing")
    labels = set(re.findall(r"^application-label[^:]*:'([^']*)'", badging, re.M))
    check("label is ours in every language", labels == {app["name"]}, ", ".join(sorted(labels)))
    target = re.search(r"targetSdkVersion:'(\d+)'", badging)
    check("target SDK", target and int(target.group(1)) == cfg["android"]["target_sdk"],
          target.group(1) if target else "missing")
    permissions = sorted(set(re.findall(r"^uses-permission: name='([^']*)'", badging, re.M)))
    allowed = {p.replace("${applicationId}", app["id"]) for p in cfg["android"]["permissions"]}
    extra = [p for p in permissions if p not in allowed]
    check("permissions within the allow list", not extra,
          "not allowed: " + ", ".join(extra) if extra else f"{len(permissions)} requested")
    check("not debuggable", "application-debuggable" not in badging)

    manifest = parse_xmltree(run([sdk.tool("aapt2"), "dump", "xmltree", "--file",
                                  "AndroidManifest.xml", apk]))
    application = children(manifest, "application")[0]
    authorities = [a for p in children(application, "provider")
                   for a in p[1].get("authorities", "").split(";")]
    foreign = [a for a in authorities if not a.startswith(app["id"] + ".")]
    check("provider authorities use our id", not foreign, ", ".join(foreign or authorities))
    check("logins stay out of backups", application[1].get("allowBackup") == "false")
    check("native libraries are extracted", application[1].get("extractNativeLibs") == "true")

    with zipfile.ZipFile(apk) as archive:
        names = archive.namelist()
        entries = set(names)
        check("no duplicate or unsafe entries", len(names) == len(entries) and not any(
            n.startswith("/") or ".." in n.split("/") for n in names), f"{len(names)} entries")

        classes = set()
        for name in names:
            if re.fullmatch(r"classes\d*\.dex", name):
                classes.update(dex_classes(archive.read(name)))
        used = [c[1]["name"] for tag in ("activity", "receiver", "provider", "service")
                for c in children(application, tag)]
        missing = [c for c in used if f"L{c.replace('.', '/')};" not in classes]
        check("every component class exists", not missing, ", ".join(missing) or f"{len(used)}")
        for category, found in launcher_activities(application).items():
            check(f"one {category.rsplit('.', 1)[1]} activity", len(found) == 1, ", ".join(found))
        wanted = [f"L{app['id'].replace('.', '/')}/{name.replace('.', '/')};" for name in BY_APP_ID]
        missing = [name for name in wanted if name not in classes]
        check("classes libkodi.so loads by application id", not missing, ", ".join(missing))

        libs = [n for n in names if n.startswith("lib/") and n.endswith(".so")]
        abis = sorted({n.split("/")[1] for n in libs})
        shipped = {abi: {n.rsplit("/", 1)[1] for n in libs if n.split("/")[1] == abi} for abi in abis}
        # Android installs one folder of lib/ only, so each must be complete. libdvdnav-<arch>.so varies.
        sets = {frozenset(re.sub(r"(libdvdnav)-\w+", r"\1", n) for n in found) for found in shipped.values()}
        check("one ABI, or complete libraries for both ARM ABIs", len(sets) == 1 and (
            len(abis) == 1 or abis == ["arm64-v8a", "armeabi-v7a"]), ", ".join(abis))
        narrow, unresolved = [], set()
        for name in libs:
            wide, align, needed = elf_info(archive.read(name))
            if wide and align < 16384:
                narrow.append(name)
            unresolved |= {(name.rsplit("/", 1)[1], n) for n in needed
                           if n not in shipped[name.split("/")[1]] and n in ("libkodi.so", "libc++_shared.so",
                                                         f"lib{app['name'].lower()}.so",
                                                         "libshairplay.so")}
        check("64 bit libraries have 16 KB segments", not narrow,
              ", ".join(narrow) or f"{len(libs)} libraries")
        check("bundled library dependencies resolve", not unresolved,
              ", ".join(f"{a} needs {b}" for a, b in sorted(unresolved)[:5]))

        css = [n for n in libs if b"DVDCSS_RAW_DEVICE" in archive.read(n)]  # only the library has it
        check("no DVD decryption (libdvdcss)", not css, ", ".join(css))

        _assets(cfg, archive, entries, check, allow_credentials)
        _artwork(sdk, apk, archive, badging, check)

    strings = run([sdk.tool("aapt2"), "dump", "strings", apk])
    marks = [s.strip() for s in strings.splitlines() if re.search(r"\bKodi\b", s)]
    check("no Kodi name in Android resources", not marks, "; ".join(marks[:5]))

    aligned = subprocess.run([sdk.tool("zipalign"), "-c", "-P", "16", "4", apk],
                             capture_output=True, check=False)
    check("zip alignment (16 KB pages)", aligned.returncode == 0)
    try:
        digest = signing.signer(sdk, apk)
        text = run([sdk.tool("apksigner"), "verify", "-v", "--print-certs", apk])
        check("signature", True, digest)
        v3 = re.search(r"\(APK Signature Scheme v3\): true", text)
        check("signature scheme v3", bool(v3))
        kind = signing.kind(digest, text)
        check("release key", kind == "release", {
            "release": "signed with the release key", "debug": "throwaway debug key",
            "unknown": f"not the key in {signing.RELEASE_CERT.name}"}[kind], FAIL if release else WARN)
        check("not signed by upstream", digest != cfg["official_signer_sha256"])
    except LanternError as exc:
        check("signature", False, str(exc).splitlines()[-1])
    return out


def _assets(cfg, archive, entries, check, allow_credentials):
    manifest_name = f"assets/{overlay.MANIFEST}"
    if not check("Kodi assets present", manifest_name in entries):
        return
    manifest = archive.read(manifest_name).decode("utf-8")
    listed = set(re.findall(r"<addon(?:\s[^>]*)?>\s*([^<\s]+)\s*</addon>", manifest))
    required = set(re.findall(r"<addon>\s*([^<\s]+)\s*</addon>", manifest))
    for name in cfg["require_addons"]:
        present = f"assets/addons/{name}/addon.xml" in entries
        check(f"add-on {name} bundled and enabled", present and name in required,
              "" if present else "files missing")
    gone = [n for n in required if f"assets/addons/{n}/addon.xml" not in entries]
    check("every required system add-on is present", not gone, ", ".join(sorted(gone)))
    left = [n for n in cfg["remove_addons"]
            if n in listed or any(e.startswith(f"assets/addons/{n}/") for e in entries)]
    check("removed add-ons are gone", not left, ", ".join(left))
    left = [e for e in entries if e.startswith("assets/") and overlay.is_removed(cfg, e[7:])]
    check("removed assets are gone", not left, f"{len(left)} left, {left[:2]}" if left else "")
    settings = "assets/system/settings/appliance.xml"
    text = archive.read(settings).decode("utf-8") if settings in entries else ""
    check("JSON-RPC closed to other apps", re.search(
        r'id="services.esenabled">\s*<default>false</default>', text) is not None)
    strings = f"assets/{overlay.STRINGS}"
    if strings in entries:
        left = [t for t in re.findall(r'^msgid "(.*)"$', archive.read(strings).decode("utf-8"),
                                      re.M) if re.search(r"\bKodi\b", t) and t != cfg["credit"]]
        check("no Kodi name in the interface strings", not left, "; ".join(left[:3]))
    missing = [n for n in overlay.LICENCES if f"assets/{n}" not in entries]
    check("licence texts and notices are included", not missing, ", ".join(missing))
    wanted = {"arm64-v8a": "android-aarch64", "armeabi-v7a": "android-armv7"}
    wanted = {wanted[n.split("/")[1]] for n in entries
              if n.startswith("lib/") and n.split("/")[1] in wanted}
    wrong = [n for n in entries if re.fullmatch(r"assets/addons/[^/]+/addon\.xml", n)
             for found in re.findall(rb"<platform>([^<]*)</platform>", archive.read(n))
             if b"android-" in found and not wanted <= set(found.decode().split())]
    check("native add-ons accept every ABI", not wrong, ", ".join(wrong))
    pycs = [e for e in entries if e.endswith(".pyc")]
    stale = [e for e in pycs if archive.read(e)[4:8] != b"\1\0\0\0"]
    check("compiled Python is usable after unpacking", not stale, f"{len(stale)} of {len(pycs)} stale")
    different = [r for r, path in overlay.walk(DISTRO / "branding/assets")
                 if f"assets/{r}" not in entries
                 or archive.read(f"assets/{r}") != path.read_bytes()]
    check("in-app artwork is ours", not different, ", ".join(different))
    junk = [e for e in entries for n in cfg["require_addons"] if e.startswith(f"assets/addons/{n}/")
            and ("__pycache__" in e or "/tests/" in e or e.endswith(".pyc"))]
    check("no build leftovers in our add-ons", not junk, ", ".join(junk[:3]))
    leaks = []
    for name in sorted(entries):
        if name.startswith("lib/") or name.endswith((".png", ".jpg", ".xbt", ".ttf", ".wav",
                                                     ".dex", ".arsc")):
            continue
        data = archive.read(name)
        leaks += [f"{kind} in {name}" for kind, pattern in SECRETS if pattern.search(data)]
    check("no secrets", not leaks, "; ".join(leaks[:8]))
    if f"assets/{overlay.PROFILE}" in entries:
        with_login = b'"password"' in archive.read(f"assets/{overlay.PROFILE}")
        check("baked profile has no password", not with_login or allow_credentials,
              "anyone with the APK can read it" if with_login else "")


def _artwork(sdk, apk, archive, badging, check):
    """The launcher shows what aapt2 resolves, so follow the resource table to the files."""
    resources = run([sdk.tool("aapt2"), "dump", "resources", apk])
    files, current = {}, None
    for line in resources.splitlines():
        head = re.match(r"\s*resource 0x[0-9a-f]+ (\S+)", line)
        if head:
            current = head.group(1)
        found = re.match(r"\s*\(([^)]*)\) \(file\) (\S+)", line)
        if found and current:
            files[current, found.group(1)] = found.group(2)
    wrong = []
    for relative, path in overlay.walk(DISTRO / "branding/res"):
        folder, name = relative.split("/")
        kind, _, density = folder.partition("-")
        stem, _, ext = name.rpartition(".")
        shipped = [v for (res, config), v in files.items()
                   if res == f"{kind}/{stem}" and config.split("-")[0] == density]
        if not shipped:
            wrong.append(f"{relative} missing")
        elif ext == "png" and not same(archive.read(shipped[0]), path.read_bytes()):
            wrong.append(f"{relative} differs")
    logo = [n for n in archive.namelist() if n.startswith("res/") and n.endswith(".xml")
            and _contains(archive.read(n), KODI_LOGO_PATH)]
    check("launcher artwork is ours", not wrong and not logo,
          ", ".join(wrong + [f"Kodi logo in {n}" for n in logo]))
    application = re.search(r"^application: .*banner='([^']*)'", badging, re.M)
    check("TV banner is set", bool(application and application.group(1)))


def report(results, log=print):
    width = max(len(name) for _, name, _ in results)
    for status, name, detail in results:
        log(f"{status:4}  {name:{width}}  {detail}".rstrip())
    failed = sum(status == FAIL for status, *_ in results)
    log(f"{len(results)} checks, {failed} failed")
    return failed == 0

"""Assembles the APK for both back ends, without Gradle.

An APK is native code and assets from Kodi, plus an Android layer (Java, resources, manifest).

* repack takes the first part from the official APK. libkodi.so has the class prefix org/xbmc/kodi
  compiled in (CCompileInfo::GetClass), so the Java classes keep that package while the application
  id, the resources and every provider authority move to ours.
* stage takes it from a finished native build, where the class prefix is our application id.

The Android layer is always compiled from the pinned tag plus our patch series, with aapt2, javac
and d8 directly. Kodi's own `make apk` runs the Gradle wrapper, which downloads Gradle, its Android
plugin and their dependencies without pinned checksums.
"""

import fnmatch
import hashlib
import os
import re
import shutil
import tempfile
import time
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from . import apkzip, fetch, maven, overlay, signing, tree
from .config import (DISTRO, LanternError, Sdk, cache_dir, kodi_version, run, source_epoch,
                     version_code)

PACKAGING = "tools/android/packaging"
ANDROID_NS = "http://schemas.android.com/apk/res/android"
TOOLS_NS = "http://schemas.android.com/tools"
A = f"{{{ANDROID_NS}}}"
COMPONENTS = ("activity", "activity-alias", "receiver", "provider", "service")
ET.register_namespace("android", ANDROID_NS)

# Native code loads these classes by application id, not by the Java package compiled into libkodi.so:
# XBMCApp.cpp (CXBMCApp::CXBMCApp) and every libandroidjni class whose name starts with "/".
# For the first two the native methods are registered on the original class, so a subclass inherits them.
# The DRM listeners register on the class they found, which must declare the methods itself: a full copy.
BY_APP_ID = ("XBMCBroadcastReceiver", "XBMCInputDeviceListener",
             "interfaces.XBMCMediaDrmOnEventListener",
             "interfaces.XBMCMediaDrmOnKeyStatusChangeListener")
COPIED = tuple(name for name in BY_APP_ID if name.startswith("interfaces."))
SHIM = """package {package};

public class {name} extends {java}.{relative}
{{
}}
"""


def template_values(cfg, version, library="kodi"):
    name, code = kodi_version(version)
    return {
        "APP_NAME": cfg["app"]["name"], "APP_NAME_LC": library, "APP_PACKAGE": cfg["app"]["id"],
        "APP_VERSION": name, "APP_VERSION_CODE_ANDROID": str(version_code(cfg, code)),
        "TARGET_MINSDK": str(cfg["android"]["min_sdk"]),
        "TARGET_SDK": str(cfg["android"]["target_sdk"]),
    }


def expand(text, values):
    def one(match):
        if match.group(1) not in values:
            raise LanternError(f"template variable without a value: {match.group(0)}")
        return values[match.group(1)]
    return re.sub(r"@([A-Z][A-Z_]+)@", one, text)


def expand_java(text, values, java_package):
    """@APP_PACKAGE@ is a class prefix in code and the application id inside a string literal."""
    out = []
    for piece in re.split(r'("(?:\\.|[^"\\\n])*")', text):
        chosen = values if piece.startswith('"') else {**values, "APP_PACKAGE": java_package}
        out.append(expand(piece, chosen))
    return "".join(out)


def absolute_class(name, package):
    if name.startswith("."):
        return package + name
    return name if "." in name else f"{package}.{name}"


def _merge(base, extra):
    """Add extra's children to base. Children with the same tag and name are merged."""
    for child in extra:
        name = child.get(A + "name")
        twin = next((c for c in base if name and c.tag == child.tag and c.get(A + "name") == name),
                    None)
        if twin is None:
            base.append(child)
        else:
            _merge(twin, child)


def merge_manifests(text, libraries, app_id, java):
    """Kodi's manifest plus what the libraries declare, with class names spelled out."""
    root = ET.fromstring(text)
    app = root.find("application")
    for component in app:
        if component.tag in COMPONENTS:
            for attribute in ("name", "targetActivity", "parentActivityName"):
                value = component.get(A + attribute)
                if value:
                    component.set(A + attribute, absolute_class(value, java))
    if app.get(A + "name"):
        app.set(A + "name", absolute_class(app.get(A + "name"), java))
    for library in libraries:
        extra = ET.fromstring(library.replace("${applicationId}", app_id))
        for child in extra:
            if child.tag == "application":
                factory = child.get(A + "appComponentFactory")
                if factory and not app.get(A + "appComponentFactory"):
                    app.set(A + "appComponentFactory", factory)
                _merge(app, child)
            elif child.tag in ("uses-permission", "permission"):
                if not any(c.tag == child.tag and c.get(A + "name") == child.get(A + "name")
                           for c in root):
                    root.append(child)
    for element in root.iter():
        for key in [k for k in element.attrib if k.startswith(f"{{{TOOLS_NS}}}")]:
            del element.attrib[key]
    root.set("package", app_id)
    app.set(A + "extractNativeLibs", "true")  # Kodi dlopens from nativeLibraryDir
    return ET.tostring(root, encoding="unicode", xml_declaration=True)


def compile_android(cfg, src, java_package, work, values, sdk, log):
    """Return (path of the linked resource APK, path of classes.dex directory)."""
    app_id = cfg["app"]["id"]
    packaging = src / PACKAGING
    libraries = maven.locked(cfg, log)
    jars, res_dirs, manifests, extra = [], [], [], []
    for library in libraries:
        if library.suffix == ".jar":
            jars.append(library)
            continue
        out = work / "aar" / library.stem
        out.mkdir(parents=True)
        with zipfile.ZipFile(library) as archive:
            for info in archive.infolist():
                apkzip.check_name(info.filename.rstrip("/"))
            archive.extractall(out)
        manifest = (out / "AndroidManifest.xml").read_text("utf-8")
        manifests.append(manifest)
        extra.append(ET.fromstring(manifest).get("package"))
        jars.append(out / "classes.jar")
        jars += sorted((out / "libs").glob("*.jar"))
        if (out / "res").is_dir():
            res_dirs.append(out / "res")

    # Resources: Kodi's (patched), then the generated values, then our artwork.
    res = work / "res"
    shutil.copytree(packaging / "xbmc/res", res)
    for directory in (packaging / "media").glob("mipmap-*"):
        shutil.copytree(directory, res / directory.name, dirs_exist_ok=True)
    (res / "values").mkdir(exist_ok=True)
    for name, target in (("strings", "values"), ("colors", "values"), ("searchable", "xml")):
        text = (packaging / f"xbmc/{name}.xml.in").read_text("utf-8")
        (res / target / f"{name}.xml").write_text(expand(text, values), "utf-8")
    shutil.copytree(DISTRO / "branding/res", res, dirs_exist_ok=True)
    for directory in [d for d in res.iterdir() if not any(d.iterdir())]:
        directory.rmdir()

    flats = []
    for index, directory in enumerate([*res_dirs, res]):
        flat = work / f"res{index:02}.zip"
        run([sdk.tool("aapt2"), "compile", "--dir", directory, "-o", flat])
        flats += ["-R", flat]
    manifest = work / "AndroidManifest.xml"
    text = expand((packaging / "xbmc/AndroidManifest.xml.in").read_text("utf-8"), values)
    manifest.write_text(merge_manifests(text, manifests, app_id, java_package), "utf-8")
    base, gen = work / "base.apk", work / "gen"
    run([sdk.tool("aapt2"), "link", "-I", sdk.jar, "--manifest", manifest, "-o", base,
         "--java", gen, "--custom-package", java_package,
         "--extra-packages", ":".join(sorted(set(extra))), "--auto-add-overlay",
         "--min-sdk-version", values["TARGET_MINSDK"],
         "--target-sdk-version", values["TARGET_SDK"],
         "--version-code", values["APP_VERSION_CODE_ANDROID"],
         "--version-name", values["APP_VERSION"], *flats])

    java = work / "java"
    for template in sorted((packaging / "xbmc/src").rglob("*.java*")):
        relative = template.relative_to(packaging / "xbmc/src").with_suffix("")
        relative = relative if relative.suffix == ".java" else relative.with_suffix(".java")
        target = java / java_package.replace(".", "/") / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(expand_java(template.read_text("utf-8"), values, java_package), "utf-8")
    if app_id != java_package:
        for relative in BY_APP_ID:
            package, _, name = f"{app_id}.{relative}".rpartition(".")
            shim = java / package.replace(".", "/") / f"{name}.java"
            shim.parent.mkdir(parents=True, exist_ok=True)
            if relative in COPIED:
                template = packaging / f"xbmc/src/{relative.replace('.', '/')}.java.in"
                shim.write_text(expand_java(template.read_text("utf-8"), values, app_id), "utf-8")
                continue
            shim.write_text(SHIM.format(package=package, name=name, java=java_package,
                                        relative=relative), "utf-8")

    classes, classpath = work / "classes", os.pathsep.join(map(str, [sdk.jar, *jars]))
    sources = work / "sources.txt"
    sources.write_text("\n".join(f'"{p}"' for d in (java, gen) for p in sorted(d.rglob("*.java"))))
    run(["javac", "-nowarn", "-proc:none", "-encoding", "UTF-8", "-source", "17", "-target", "17",
         "-g:source,lines", "-Xlint:none", "-d", classes, "-classpath", classpath, f"@{sources}"])
    own = work / "own.jar"
    with zipfile.ZipFile(own, "w") as jar:
        for path in sorted(classes.rglob("*.class")):
            jar.writestr(zipfile.ZipInfo(path.relative_to(classes).as_posix()), path.read_bytes())
    dex = work / "dex"
    dex.mkdir()
    run([sdk.tool("d8"), "--release", "--min-api", values["TARGET_MINSDK"], "--lib", sdk.jar,
         "--output", dex, own, *jars], env={**os.environ, "JAVA_OPTS": "-Xmx1500m"})
    return base, dex


def android_layer(cfg, src, series, java_package, work, values, sdk, log):
    """compile_android with its result cached by every input, for quick add-on iterations."""
    digest = hashlib.sha256(repr((cfg["kodi"]["commit"], sorted(values.items()), java_package,
                                  sorted(cfg["android"].items()))).encode())
    for path in (Path(__file__), maven.LOCK, *series):
        digest.update(path.read_bytes())
    for relative, path in overlay.walk(DISTRO / "branding/res"):
        digest.update(relative.encode() + b"\0" + path.read_bytes())
    cached = cache_dir() / "android" / digest.hexdigest()[:24]
    if not cached.exists():
        base, dex = compile_android(cfg, src, java_package, work, values, sdk, log)
        staged = cached.with_name(f"{cached.name}.{os.getpid()}.tmp")
        shutil.copytree(dex, staged)
        shutil.copyfile(base, staged / "base.apk")
        try:
            staged.rename(cached)
        except OSError:  # another run finished first
            shutil.rmtree(staged)
    return cached / "base.apk", cached


def patched_assets(src, series):
    """Asset files our patches change, and the patches' native paths, which a repack ignores."""
    assets, removed, native = {}, set(), set()
    for path in tree.patched_paths(series):
        top = path.split("/", 1)[0]
        if top in ("addons", "system", "media") or path == "privacy-policy.txt":
            if re.match(r"addons/skin\.[^/]+/media/", path):
                raise LanternError(f"skin textures are packed into .xbt, a repack cannot use {path}")
            if (src / path).exists():
                assets[path] = (src / path).read_bytes()
            else:
                removed.add(path)
        elif top in ("xbmc", "lib"):
            native.add(path)
    return assets, removed, native


def assemble(cfg, abi, out, entries, src, series, library, java_package, assets=None,
             dropped=(), profile=None, log=print):
    """Combine native code and assets (name -> Entry) with the Android layer and our overlay."""
    os.environ["SOURCE_DATE_EPOCH"] = str(source_epoch(cfg))
    started, sdk, assets = time.monotonic(), Sdk(cfg), assets or {}
    if f"lib/{abi}/lib{library}.so" not in entries:
        raise LanternError(f"no lib/{abi}/lib{library}.so in the input")
    values = template_values(cfg, tree.version(src), library)
    with tempfile.TemporaryDirectory(prefix="lantern-package-") as tmp:
        work = Path(tmp)
        base, dex = android_layer(cfg, src, series, java_package, work, values, sdk, log)
        log(f"Android layer ready ({time.monotonic() - started:.1f} s)")
        names = {n[len("assets/"):] for n in entries if n.startswith("assets/")}
        files, removed = overlay.build(
            cfg, lambda n: assets.get(n) or entries[f"assets/{n}"].content(), names, profile,
            log=log)
        for name in removed | set(dropped):
            entries.pop(f"assets/{name}", None)
        for name in [n for n in entries if overlay.pyc_source(n)]:
            source = entries.get(overlay.pyc_source(name))
            data = overlay.unchecked_pyc(entries[name].content(), source.size if source else -1)
            if data is None:
                del entries[name]
            else:
                entries[name] = apkzip.Entry.from_bytes(name, data)
        for name, data in {**assets, **files}.items():
            entries[f"assets/{name}"] = apkzip.Entry.from_bytes(f"assets/{name}", data)
        for entry in apkzip.read_raw(base):
            entries[entry.name] = entry
        for path in sorted(dex.glob("*.dex")):
            entries[path.name] = apkzip.Entry.from_bytes(path.name, path.read_bytes())
        unsigned = work / "unsigned.apk"
        apkzip.write(unsigned, entries.values())
        out = Path(out)
        out.parent.mkdir(parents=True, exist_ok=True)
        signing.sign(sdk, unsigned, out)
    log(f"{out} {out.stat().st_size} bytes, {time.monotonic() - started:.1f} s")
    return out


def repack(cfg, abi, out, profile=None, log=print):
    """Build from the official APK."""
    official = fetch.official_apk(cfg, abi, log)
    signer = signing.signer(Sdk(cfg), official)
    if signer != cfg["official_signer_sha256"]:
        raise LanternError(f"{official.name} is signed by {signer}, not the XBMC Foundation")
    src, series = tree.patched(cfg, log)
    assets, dropped, native = patched_assets(src, series)
    if native:
        log("warning: native code patches have no effect in a repack:\n  "
            + "\n  ".join(sorted(native)))
    entries = {e.name: e for e in apkzip.read_raw(
        official, lambda n: n.startswith(("assets/", "lib/")))}
    for name in [n for n in entries for pattern in cfg["repack"]["remove_libs"]
                 if fnmatch.fnmatchcase(n, f"lib/{abi}/{pattern}")]:
        log(f"left out: {name}")
        del entries[name]
    return assemble(cfg, abi, out, entries, src, series, "kodi", cfg["kodi"]["java_package"],
                    assets, dropped, profile, log)


def hide_path(data, path):
    """Replace a build path by a neutral one of the same length, so that offsets stay valid.

    Compilers and Python store the names of source files in what they produce.
    """
    old = os.fsencode(str(path).rstrip("/"))
    if not old.startswith(b"/") or old.count(b"/") < 2:  # "/work/" may be part of ordinary text
        raise LanternError(f"--hide-path needs an absolute path of two folders or more: {path}")
    return data.replace(old + b"/", (b"/usr/src/lantern".ljust(len(old), b"_")[:len(old)]) + b"/")


def staged(cfg, abi, directory, hide=None):
    """(name -> Entry, library name) from tools/android/packaging/xbmc after `make stage`.

    A failed `make apk` leaves the same files behind, as Gradle is its last step.
    """
    directory = Path(directory)
    entries = {}
    for path in sorted(directory.rglob("*")):
        relative = path.relative_to(directory)
        name = relative.as_posix()
        # The same files Gradle skips (ignoreAssetsPattern in build.gradle.in).
        if (not name.startswith(("assets/", f"lib/{abi}/")) or not path.is_file()
                or any(part.startswith(".") or part.endswith("~") for part in relative.parts)):
            continue
        data = path.read_bytes()
        entries[name] = apkzip.Entry.from_bytes(name, hide_path(data, hide) if hide else data)
    if f"assets/{overlay.MANIFEST}" not in entries:
        raise LanternError(f"{directory} has no staged assets, run make stage first")
    # An unpatched tree names the library after APP_NAME, see patch 0001.
    library = next((n for n in ("kodi", cfg["app"]["name"].lower())
                    if f"lib/{abi}/lib{n}.so" in entries), "kodi")
    marker = cfg["app"]["id"].encode()
    if marker not in entries.get(f"lib/{abi}/lib{library}.so",
                                 apkzip.Entry.from_bytes("x", b"")).content():
        raise LanternError(f"lib{library}.so was not built with APP_PACKAGE {cfg['app']['id']}")
    return entries, library


# Generated by the Python build. They differ between ABIs and nothing reads them on a device.
BUILD_RECORDS = ("*/build-details.json", "*.dist-info/RECORD", "*.dist-info/direct_url.json")


def merge(first, second):
    """Entries of two ABIs in one APK. Android installs the libraries of one ABI only, assets are shared."""
    out = {**second, **first}
    for name in first.keys() & second.keys():
        a, b = first[name], second[name]
        if (a.crc, a.size) == (b.crc, b.size):
            continue
        source = overlay.pyc_source(name)
        if source:  # bytecode is the same for every ABI, but it holds the build path
            if source not in first or first[source].content() != second[source].content():
                raise LanternError(f"{source} differs between the ABIs")
        elif re.fullmatch(r"assets/addons/[^/]+/addon\.xml", name):
            out[name] = apkzip.Entry.from_bytes(name, _all_platforms(a.content(), b.content(), name))
        elif not any(fnmatch.fnmatchcase(name, pattern) for pattern in BUILD_RECORDS):
            raise LanternError(f"{name} differs between the ABIs")
    return out


def _all_platforms(first, second, name):
    """An addon.xml of a native add-on that names the platforms of both builds."""
    pattern = rb"<platform>([^<]*)</platform>"
    both = [re.findall(pattern, text) for text in (first, second)]
    if [len(found) for found in both] != [1, 1] or (
            re.sub(pattern, b"", first) != re.sub(pattern, b"", second)):
        raise LanternError(f"{name} differs between the ABIs in more than its platform")
    names = b" ".join(dict.fromkeys(b" ".join(found[0] for found in both).split()))
    return re.sub(pattern, lambda _: b"<platform>" + names + b"</platform>", first)


def stage(cfg, stages, out, profile=None, hide=None, log=print):
    """Build from one native build, or from several into one APK. stages is {abi: directory}."""
    entries, libraries = {}, set()
    for abi, directory in stages.items():
        found, library = staged(cfg, abi, directory, hide)
        entries = merge(entries, found)
        libraries.add(library)
    if len(libraries) != 1:
        raise LanternError("the native builds name their library differently")
    src, series = tree.patched(cfg, log)
    return assemble(cfg, next(iter(stages)), out, entries, src, series, library, cfg["app"]["id"],
                    profile=profile, log=log)

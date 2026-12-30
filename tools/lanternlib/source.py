"""Source back end: compiles the pinned Kodi tag with our patch series.

Follows docs/README.Android.md of the tag. Every step is recorded in a stamp file, so a rerun
continues where the last one stopped. Packaging is ours (package.py), so Gradle is not involved.
"""

import hashlib
import os
import re
import shlex
import subprocess
import time
from pathlib import Path

from . import package, tree
from .config import LanternError, Sdk, source_epoch

HOSTS = {
    "arm64-v8a": "aarch64-linux-android",
    "armeabi-v7a": "arm-linux-androideabi",
    "x86": "i686-linux-android",
    "x86_64": "x86_64-linux-android",
}


def branded_version(text, cfg):
    """version.txt with the names from distro.json. ADDON_API and VERSION_* stay Kodi's."""
    app = cfg["app"]
    values = {"APP_NAME": app["name"], "COMPANY_NAME": app["company"], "APP_PACKAGE": app["id"],
              "DEV_NAME": app["company"]}
    for key, value in values.items():
        text, count = re.subn(rf"^{key} .*$", lambda _, k=key, v=value: f"{k} {v}", text, flags=re.M)
        if count != 1:
            raise LanternError(f"version.txt: expected one {key} line, found {count}")
    return text


class Plan:
    """The commands of a build. `--dry-run` prints them."""

    def __init__(self, cfg, abi, work, jobs, build_type="Release"):
        if abi not in HOSTS:
            raise LanternError(f"unsupported ABI {abi} (known: {', '.join(HOSTS)})")
        self.cfg, self.abi, self.jobs = cfg, abi, jobs
        # tools/depends configures inside the source tree, so every ABI gets a tree of its own.
        self.root = Path(work).resolve()
        self.work = self.root / abi
        self.src = self.work / "xbmc"
        self.build_dir = self.work / "kodi"
        self.prefix = self.work / "depends"
        self.sdk = Sdk(cfg)
        self.build_type = build_type
        self.stamps = self.work / "stamps"
        self.definitions = self.work / "addon-definitions"

    def env(self):
        return {**os.environ, "SOURCE_DATE_EPOCH": str(source_epoch(self.cfg)), "TZ": "UTC",
                "LC_ALL": "C.UTF-8", "ANDROID_HOME": str(self.sdk.root),
                "KODI_MIRROR": self.cfg["mirrors"][0]}

    def steps(self):
        """(name, directory, command)."""
        depends = self.src / "tools/depends"
        make = ["make", f"-j{self.jobs}"]
        addons = " ".join(self.cfg["source"]["binary_addons"])
        # Kodi's own CMake step downloads more libraries, and ignores the KODI_MIRROR variable that
        # tools/depends reads from the environment.
        options = [f"-DKODI_MIRROR={self.cfg['mirrors'][0]}", *self.cfg["source"]["cmake_options"]]
        yield "bootstrap", depends, ["./bootstrap"]
        yield "configure", depends, [
            "./configure", f"--host={HOSTS[self.abi]}", f"--prefix={self.prefix}",
            f"--with-tarballs={self.root / 'tarballs'}", f"--with-sdk-path={self.sdk.root}",
            f"--with-ndk-path={self.sdk.ndk}", f"--with-ndk-api={self.cfg['android']['min_sdk']}",
            f"--enable-debug={'yes' if self.build_type == 'Debug' else 'no'}"]
        yield "depends", depends, make
        if addons:
            yield "binary-addons", depends, [*make, "-C", "target/binary-addons",
                                             f"ADDONS={addons}",
                                             f"ADDONS_DEFINITION_DIR={self.definitions}"]
        yield "cmake", self.src, ["make", "-C", "tools/depends/target/cmakebuildsys",
                                  f"BUILD_DIR={self.build_dir}",
                                  "CMAKE_EXTRA_ARGUMENTS=" + " ".join(options)]
        yield "compile", self.build_dir, make
        yield "stage", self.build_dir, ["make", "stage"]

    def tree_key(self):
        """Changes when the native build would. Java and resource patches are packaged later."""
        digest = hashlib.sha256(self.cfg["kodi"]["commit"].encode())
        for patch in tree.patches():
            if any(not path.startswith("tools/android/packaging/xbmc/")
                   for path in tree.patched_paths([patch])):
                digest.update(patch.read_bytes())
        digest.update(repr([self.cfg["app"][k] for k in ("name", "company", "id")]
                           + [self.cfg["source"]]).encode())
        return digest.hexdigest()

    def prepare(self, log):
        """Check out, patch and brand the tree. Refuses to build a tree from another series."""
        marker = self.work / "tree.key"
        if self.src.exists():
            if not marker.exists() or marker.read_text() != self.tree_key():
                raise LanternError(f"{self.src} was made from other patches or settings, "
                                   "use another --work directory or delete it")
            return
        self.work.mkdir(parents=True, exist_ok=True)
        tree.checkout(self.cfg, self.src, log)
        tree.apply_series(self.src, tree.patches(), log)
        version = self.src / "version.txt"
        version.write_text(branded_version(version.read_text("utf-8"), self.cfg), "utf-8")
        # Pinned commits. By default the build takes the tip of each add-on's branch.
        for name, where in self.cfg["source"]["binary_addons"].items():
            directory = self.definitions / name
            directory.mkdir(parents=True, exist_ok=True)
            (directory / f"{name}.txt").write_text(f"{name} {where}\n")
            (directory / "platforms.txt").write_text("all\n")
        marker.write_text(self.tree_key())


def build(cfg, abi, out, work, jobs=None, build_type="Release", profile=None, dry_run=False,
          until=None, log=print):
    plan = Plan(cfg, abi, work, jobs or os.cpu_count() or 1, build_type)
    if dry_run:
        for name, directory, command in plan.steps():
            log(f"# {name}\ncd {shlex.quote(str(directory))} && {shlex.join(command)}")
        return None
    if not plan.sdk.ndk.is_dir():
        raise LanternError(f"missing NDK: {plan.sdk.ndk}")
    plan.prepare(log)
    plan.stamps.mkdir(exist_ok=True)
    for name, directory, command in plan.steps():
        stamp = plan.stamps / name
        want = shlex.join(c for c in command if not c.startswith("-j"))
        if stamp.exists() and stamp.read_text() == want:
            log(f"{name}: done earlier")
        else:
            started, logfile = time.monotonic(), plan.stamps / f"{name}.log"
            log(f"{name}: {shlex.join(command)} > {logfile}")
            with open(logfile, "wb") as handle:
                code = subprocess.run(command, cwd=directory, env=plan.env(), stdout=handle,
                                      stderr=subprocess.STDOUT, check=False).returncode
            if code:
                tail = logfile.read_text("utf-8", "replace").splitlines()[-30:]
                raise LanternError(f"{name} failed ({code}):\n" + "\n".join(tail))
            failed = plan.src / "cmake/addons/.failure"  # make itself reports success
            if name == "binary-addons" and failed.exists():
                raise LanternError(f"add-ons not built: {failed.read_text().split()}, see {logfile}")
            stamp.write_text(want)
            log(f"{name}: {time.monotonic() - started:.0f} s")
        if name == until:
            return None
    return package.stage(cfg, {abi: plan.build_dir / "tools/android/packaging/xbmc"}, out, profile,
                         plan.root if len(plan.root.parts) > 2 else None, log)

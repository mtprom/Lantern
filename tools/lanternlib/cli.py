"""Command line."""

import argparse
import json
import os
import sys
from pathlib import Path

from . import art, bundle, config, fetch, maven, notices, overlay, package, source, verify


def parser():
    top = argparse.ArgumentParser(prog="lantern", description="Builds the Lantern distribution.")
    top.add_argument("--config", help="another distro.json")
    commands = top.add_subparsers(dest="command", required=True)

    def add(name, text):
        return commands.add_parser(name, help=text, description=text)

    cmd = add("fetch", "Download official APKs and check their pinned hashes")
    cmd.add_argument("--abi", action="append", help="default: every pinned ABI but x86")
    cmd = add("overlay", "Lay our add-ons, artwork and defaults over a Kodi asset directory")
    cmd.add_argument("--into", required=True)
    cmd.add_argument("--profile", help="provisioning profile to bake in")
    cmd = add("repack", "Build an APK from the official one")
    cmd.add_argument("--abi", required=True)
    cmd.add_argument("--profile", help="provisioning profile to bake in")
    cmd.add_argument("--out")
    cmd = add("source", "Build an APK from source")
    cmd.add_argument("--abi", required=True, choices=sorted(source.HOSTS))
    cmd.add_argument("--work", required=True, help="build directory, at least 10 GB per ABI")
    cmd.add_argument("--jobs", type=int)
    cmd.add_argument("--build-type", default="Release", choices=["Release", "Debug"])
    cmd.add_argument("--profile", help="provisioning profile to bake in")
    cmd.add_argument("--until", help="stop after this step, for example depends")
    cmd.add_argument("--dry-run", action="store_true", help="print the commands only")
    cmd.add_argument("--out")
    cmd = add("source-bundle", "Pack the complete corresponding source of a source build")
    cmd.add_argument("--tarballs", required=True, help="<work>/tarballs of the finished build")
    cmd.add_argument("--build", required=True, help="<work>/<abi>, with the folders xbmc and depends")
    cmd.add_argument("--out", required=True)
    cmd = add("notices", "Collect the licence texts of the bundled libraries into LICENSES")
    cmd.add_argument("--tarballs", required=True, help="<work>/tarballs of the finished build")
    cmd.add_argument("--build", required=True, help="<work>/<abi>, with the folders xbmc and depends")
    cmd = add("native-key", "Print a cache key that changes when a source build must start over")
    cmd.add_argument("--abi", required=True, choices=sorted(source.HOSTS))
    cmd = add("package", "Build an APK from native builds that ran make stage (or make apk)")
    cmd.add_argument("--stage", required=True, action="append", type=stage, metavar="ABI=DIR",
                     help="DIR is tools/android/packaging/xbmc inside the CMake build directory; "
                          "repeat it to put several ABIs in one APK")
    cmd.add_argument("--hide-path", metavar="DIR",
                     help="build directory whose name must not appear in the APK")
    cmd.add_argument("--profile", help="provisioning profile to bake in")
    cmd.add_argument("--out")
    cmd = add("verify", "Inspect a finished APK")
    cmd.add_argument("apk")
    cmd.add_argument("--release", action="store_true", help="also fail on a throwaway key")
    cmd.add_argument("--allow-baked-credentials", action="store_true")
    cmd.add_argument("--json", action="store_true")
    add("art", "Redraw distro/branding for the name in distro.json")
    add("deps", "Resolve the Java libraries again and rewrite java-deps.lock.json")
    return top


def stage(text):
    abi, _, directory = text.partition("=")
    if abi not in source.HOSTS or not directory:
        raise argparse.ArgumentTypeError(f"expected ABI=DIR with one of {', '.join(source.HOSTS)}")
    return abi, directory


def default_out(cfg, name):
    return Path(os.environ.get("LANTERN_OUT", "out")) / (
        f"{cfg['app']['name'].lower()}-{name}.apk")


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        return run(args)
    except config.LanternError as exc:
        print(f"lantern: {exc}", file=sys.stderr)
        return 1


def run(args):
    cfg = config.load(args.config)
    if args.command == "fetch":
        for abi in args.abi or [a for a in cfg["official_apks"] if a != "x86"]:
            print(fetch.official_apk(cfg, abi))
    elif args.command == "overlay":
        overlay.apply_to_dir(cfg, args.into, args.profile)
    elif args.command == "repack":
        package.repack(cfg, args.abi, args.out or default_out(cfg, f"{args.abi}-repack"), args.profile)
    elif args.command == "source":
        source.build(cfg, args.abi, args.out or default_out(cfg, f"{args.abi}-source"), args.work,
                     args.jobs, args.build_type, args.profile, args.dry_run, args.until)
    elif args.command == "source-bundle":
        bundle.build(cfg, args.tarballs, args.build, args.out)
    elif args.command == "notices":
        notices.write(cfg, args.tarballs, args.build)
    elif args.command == "native-key":
        print(f"{args.abi}-{source.Plan(cfg, args.abi, '.', 1).tree_key()[:20]}")
    elif args.command == "package":
        stages = dict(args.stage)
        name = "tv" if len(stages) > 1 else f"{next(iter(stages))}-source"
        package.stage(cfg, stages, args.out or default_out(cfg, name), args.profile, args.hide_path)
    elif args.command == "verify":
        if not Path(args.apk).is_file():
            raise config.LanternError(f"no such file: {args.apk}")
        results = verify.verify(cfg, args.apk, args.release, args.allow_baked_credentials)
        if args.json:
            print(json.dumps([dict(zip(("status", "check", "detail"), r)) for r in results],
                             indent=2))
            return int(any(r[0] == verify.FAIL for r in results))
        return 0 if verify.report(results) else 1
    elif args.command == "art":
        art.write_all(cfg["app"]["name"], config.DISTRO / "branding")
        for target, drawn in art.IN_ADDONS.items():
            (config.ROOT / "addons" / target).write_bytes((config.DISTRO / "branding" / drawn).read_bytes())
    elif args.command == "deps":
        print(maven.write_lock(cfg))
    return 0

#!/usr/bin/env python3
"""Inspect the arm64 deployment target of installed SPE and Homebrew runtime code."""
import argparse
import json
import os
import plistlib
from pathlib import Path
import re
import subprocess
import sys
from runpy import run_path


def version(value):
    parts = value.split(".")
    if not 1 <= len(parts) <= 3 or not all(p.isdecimal() for p in parts):
        raise ValueError(f"invalid macOS version {value!r}")
    return tuple(map(int, parts + ["0"] * (3 - len(parts))))


def minimum(output):
    for command in output.split("Load command "):
        if "cmd LC_BUILD_VERSION" in command and re.search(r"(?m)^\s*platform\s+MACOS\s*$", command):
            match = re.search(r"(?m)^\s*minos\s+([\d.]+)\s*$", command)
        elif "cmd LC_VERSION_MIN_MACOSX" in command:
            match = re.search(r"(?m)^\s*version\s+([\d.]+)\s*$", command)
        else:
            continue
        if match:
            return match[1]
    raise ValueError(f"missing arm64 macOS deployment target: {output.strip()}")


def macho_runtime(path):
    with path.open("rb") as stream:
        header = stream.read(16)
    if header[:4] == bytes.fromhex("cffaedfe"):  # thin 64-bit Mach-O
        return int.from_bytes(header[12:16], "little") in (2, 6, 8)  # executable, dylib, bundle
    # Universal Mach-O: skip static inputs; vtool will select the arm64 slice.
    if header[:4] in (bytes.fromhex("cafebabe"), bytes.fromhex("cafebabf")):
        return path.suffix not in (".o", ".a") and 0 < int.from_bytes(header[4:8], "big") <= 32
    return False


def signature_target(path):
    # A framework/app main can seal resources relative to its bundle directory.
    # Verify the exact framework version, or the app identified by its Info.plist.
    version_dir = path.parent
    framework = version_dir.parent.parent
    if (version_dir.parent.name == "Versions" and framework.suffix == ".framework"
            and path.name == framework.stem):
        return ["--bundle-version", version_dir.name, framework]
    contents = path.parent.parent
    app = contents.parent
    if path.parent.name == "MacOS" and contents.name == "Contents" and app.suffix == ".app":
        with (contents / "Info.plist").open("rb") as info:
            if plistlib.load(info).get("CFBundleExecutable") == path.name:
                return [app]
    return [path]


def check_managed_links(path, roots, system_library):
    commands = subprocess.check_output(["otool", "-arch", "arm64", "-l", path], text=True)
    libraries = []
    rpaths = []
    for section in re.split(r"(?m)^Load command \d+$", commands):
        match = re.search(r"(?m)^\s*cmd (LC_[A-Z_]+)$", section)
        if not match:
            continue
        cmd = match[1]
        if cmd == "LC_DYLD_ENVIRONMENT":
            raise ValueError(f"dynamic loader environment override in {path}")
        if cmd == "LC_RPATH" or (cmd.endswith("DYLIB") and cmd != "LC_ID_DYLIB"):
            value = re.search(r"(?m)^\s*(?:path|name) (.+) \(offset \d+\)$", section)
            if not value:
                raise ValueError(f"malformed {cmd} in {path}")
            (rpaths if cmd == "LC_RPATH" else libraries).append(value[1])

    def allowed(candidate):
        if system_library(str(candidate)):
            return True
        return candidate.exists() and any(candidate.resolve().is_relative_to(root) for root in roots)

    def anchored(name):
        if name.startswith("@loader_path/"):
            return path.parent / name.removeprefix("@loader_path/")
        # Only an executable can resolve its own @executable_path in isolation.
        if name.startswith("@executable_path/"):
            with path.open("rb") as binary:
                if int.from_bytes(binary.read(16)[12:16], "little") == 2:
                    return path.parent / name.removeprefix("@executable_path/")
        if Path(name).is_absolute():
            return Path(name)
        raise ValueError(f"unresolved dynamic loader path {name} in {path}")

    search = [anchored(name) for name in rpaths]
    if not all(allowed(directory) for directory in search):
        raise ValueError(f"rpath outside installed receipt dependencies in {path}: {search}")
    for library in libraries:
        if library.startswith("@rpath/"):
            candidates = [directory / library.removeprefix("@rpath/") for directory in search]
        else:
            candidates = [anchored(library)]
        if not any(allowed(candidate) for candidate in candidates):
            raise ValueError(f"{path} loads {library} outside its installed receipt dependencies")


def native_files(root, seen):
    if not root.is_dir():
        raise ValueError(f"missing runtime directory: {root}")
    for directory, directories, files in os.walk(root):
        directories.sort()
        for filename in sorted(files):
            path = Path(directory, filename)
            if path.is_symlink() or not path.is_file():
                continue
            info = path.stat()
            identity = (info.st_dev, info.st_ino)
            if identity not in seen and macho_runtime(path):
                seen.add(identity)
                yield path


def staged_linkage(keg, mac_checks):
    # Report every accidental build-machine link in one pass, before bottling.
    errors = []
    libraries = set()
    for path in native_files(keg, set()):
        linkage = subprocess.check_output(["otool", "-arch", "arm64", "-L", path], text=True)
        print(linkage, end="")
        libraries.update(line.strip().split(" (compatibility version", 1)[0]
                         for line in linkage.splitlines()[1:])
        try:
            mac_checks["inspect_system_linkage"](path)
        except ValueError as error:
            errors.append(str(error))
    print("Native libraries in the staged SPE keg:", *sorted(libraries), sep="\n", file=sys.stderr)
    if errors:
        raise ValueError("Unsafe build-machine linkage:\n" + "\n".join(errors))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--staged-linkage", action="store_true",
                        help="report linkage across the source-built keg before bottling")
    args = parser.parse_args()
    keg = Path(subprocess.check_output(["brew", "--prefix", "spe"], text=True).strip()).resolve()
    mac_audit = Path(__file__).resolve().parents[1] / "macos/audit.py"
    mac_checks = run_path(str(mac_audit))
    if args.staged_linkage:
        return staged_linkage(keg, mac_checks)
    cellar = keg.parent.parent
    dependencies = json.loads((keg / "INSTALL_RECEIPT.json").read_bytes())["runtime_dependencies"]
    kegs = [keg] + [cellar / dep["full_name"].split("/")[-1] / dep["pkg_version"] for dep in dependencies]
    major = subprocess.check_output(["sw_vers", "-productVersion"], text=True).split(".")[0]
    limit = {"15": "15.0", "26": "26.0.1"}[major]
    vtool = subprocess.check_output(["xcrun", "--find", "vtool"], text=True).strip()
    seen = set()
    inspected = set()
    python = (keg / "libexec/cpython/bin/python3.13").resolve()
    checked_python = False
    print("path\tminimum_macos\ttested_limit\tcodesign_strict")
    for root in kegs:
        for path in native_files(root, seen):
            if root == keg:
                mac_checks["inspect_system_linkage"](path)
            else:
                check_managed_links(path, kegs, mac_checks["system_library"])
            result = subprocess.check_output([vtool, "-arch", "arm64", "-show-build", path], text=True)
            target = minimum(result)
            subprocess.run(["/usr/bin/codesign", "--verify", "--strict", *signature_target(path)], check=True)
            print(f"{path.relative_to(cellar)}\t{target}\t{limit}\tverified")
            if version(target) > version(limit):
                raise ValueError(f"{path} requires macOS {target}, above {limit}")
            inspected.add(root.parent.name)
            if path == python:
                checked_python = True
    if not checked_python:
        raise ValueError(f"private Python was absent from the Mach-O audit: {python}")
    missing = {"spe", "git"} - inspected
    if missing:
        raise ValueError(f"no arm64 runtime code found for {sorted(missing)}")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Inspect the arm64 deployment target of installed SPE and Homebrew runtime code."""
import json
import os
import plistlib
from pathlib import Path
import re
import subprocess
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


def main():
    keg = Path(subprocess.check_output(["brew", "--prefix", "spe"], text=True).strip()).resolve()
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
    # Apply the same Mach-O load-command checks used by the standalone source build.
    mac_audit = Path(__file__).resolve().parents[1] / "macos/audit.py"
    inspect_system_linkage = run_path(str(mac_audit))["inspect_system_linkage"]
    print("path\tminimum_macos\ttested_limit\tcodesign_strict")
    for root in kegs:
        if not root.is_dir():
            raise ValueError(f"missing dependency: {root}")
        for directory, directories, files in os.walk(root):
            directories.sort()
            for filename in sorted(files):
                path = Path(directory, filename)
                if path.is_symlink() or not path.is_file():
                    continue
                identity = (path.stat().st_dev, path.stat().st_ino)
                if identity in seen:
                    continue
                seen.add(identity)
                if not macho_runtime(path):
                    continue
                if root == keg:
                    inspect_system_linkage(path)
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

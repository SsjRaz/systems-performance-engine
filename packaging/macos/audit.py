"""Verify every payload symlink and Mach-O; sign individual code objects on a signing builder."""

import os
from pathlib import Path
import subprocess
import sys


def read(*args):
    return subprocess.check_output(args, text=True, stderr=subprocess.STDOUT).strip()


def system_library(path):
    return path.startswith(("/usr/lib/", "/System/Library/")) and ".." not in Path(path).parts


def inspect_binary(path):
    if read("lipo", "-archs", path).split() != ["arm64"]:
        raise ValueError(f"Unexpected architecture: {path}")
    dependencies = read("otool", "-L", path).splitlines()[1:]
    for row in dependencies:
        dep = row.strip().split(" (compatibility version", 1)[0]
        if not system_library(dep):
            raise ValueError(f"{path} loads an external library: {dep}")

    commands = read("otool", "-l", path)
    minima = []
    for line in commands.splitlines():
        fields = line.split()
        if fields in (["cmd", "LC_RPATH"], ["cmd", "LC_DYLD_ENVIRONMENT"]):
            raise ValueError(f"Unexpected dynamic loader override: {path}")
        if fields[:1] == ["minos"]:
            minima.append(tuple(map(int, fields[1].split("."))))
    if not minima or any((v + (0, 0))[:3] > (15, 0, 0) for v in minima):
        raise ValueError(f"Incompatible deployment target for {path}: {minima}")


def main():
    root = Path(sys.argv[1]).resolve(strict=True)
    native = []
    # Mach-O and universal binary magic, in either byte order.
    magic = {bytes.fromhex(value) for value in (
        "cefaedfe", "feedface", "cffaedfe", "feedfacf",
        "cafebabe", "bebafeca", "cafebabf", "bfbafeca",
    )}
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            if path.readlink().is_absolute() or not path.resolve(strict=True).is_relative_to(root):
                raise ValueError(f"Non-relocatable or escaping symlink: {path}")
        elif path.is_file():
            with path.open("rb") as stream:
                if stream.read(4) in magic:
                    inspect_binary(path)
                    native.append(path)

    expected = root / "usr/local/libexec/spe/bin"
    if not all(expected / name in native for name in ("spe", "git", "python3.13")):
        raise ValueError("A required native executable is missing")
    for path in native:
        if identity := os.environ.get("SPE_APPLICATION_IDENTITY"):
            subprocess.run(["codesign", "--force", "--options", "runtime", "--timestamp",
                            "--sign", identity, path], check=True)
            metadata = read("codesign", "--display", "--verbose=4", path)
            if "TeamIdentifier=" + os.environ["SPE_TEAM_ID"] not in metadata.splitlines():
                raise ValueError(f"Unexpected signing team: {path}")
        subprocess.run(["codesign", "--verify", "--strict", path], check=True)
    print(f"Verified {len(native)} arm64 Mach-O files for macOS 15.0 and later")


if __name__ == "__main__":
    main()

"""Verify every payload symlink and Mach-O; sign individual code objects on a signing builder."""

import argparse
import os
from pathlib import Path
import subprocess


def read(*args):
    return subprocess.check_output(args, text=True, stderr=subprocess.STDOUT).strip()


def system_library(path):
    return path.startswith(("/usr/lib/", "/System/Library/")) and ".." not in Path(path).parts


def inspect_system_linkage(path):
    dependencies = read("otool", "-L", path).splitlines()[1:]
    for row in dependencies:
        dep = row.strip().split(" (compatibility version", 1)[0]
        if not system_library(dep):
            raise ValueError(f"{path} loads an external library: {dep}")

    commands = read("otool", "-l", path)
    for line in commands.splitlines():
        fields = line.split()
        if fields in (["cmd", "LC_RPATH"], ["cmd", "LC_DYLD_ENVIRONMENT"]):
            raise ValueError(f"Unexpected dynamic loader override: {path}")
    return commands


def inspect_binary(path):
    if read("lipo", "-archs", path).split() != ["arm64"]:
        raise ValueError(f"Unexpected architecture: {path}")
    commands = inspect_system_linkage(path)
    minima = []
    for line in commands.splitlines():
        fields = line.split()
        if fields[:1] == ["minos"]:
            minima.append(tuple(map(int, fields[1].split("."))))
    if not minima or any((v + (0, 0))[:3] > (15, 0, 0) for v in minima):
        raise ValueError(f"Incompatible deployment target for {path}: {minima}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("payload", type=Path)
    parser.add_argument("--sign", action="store_true", help="sign staged code before verification")
    args = parser.parse_args()
    root = args.payload.resolve(strict=True)
    identity = os.environ.get("SPE_APPLICATION_IDENTITY")
    team = os.environ.get("SPE_TEAM_ID")
    if bool(identity) != bool(team) or args.sign and not identity:
        parser.error("Developer ID Application identity and team must be supplied together")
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
        if args.sign:
            subprocess.run(["codesign", "--force", "--options", "runtime", "--timestamp",
                            "--sign", identity, path], check=True)
        verify = ["codesign", "--verify", "--strict"]
        if identity:
            # Apple Developer ID Application leaf and issuer certificate extensions.
            requirement = ('anchor apple generic and certificate 1[field.1.2.840.113635.100.6.2.6] exists '
                           'and certificate leaf[field.1.2.840.113635.100.6.1.13] exists '
                           f'and certificate leaf[subject.OU] = "{team}"')
            verify.append("-R=" + requirement)
            metadata = read("codesign", "--display", "--verbose=4", path).splitlines()
            if ("Authority=" + identity not in metadata or "TeamIdentifier=" + team not in metadata
                    or not any("(runtime)" in line for line in metadata)
                    or not any(line.startswith("Timestamp=") for line in metadata)):
                raise ValueError(f"Unexpected code signature, timestamp or runtime options: {path}")
        subprocess.run([*verify, path], check=True)
    print(f"Verified {len(native)} arm64 Mach-O files for macOS 15.0 and later")


if __name__ == "__main__":
    main()

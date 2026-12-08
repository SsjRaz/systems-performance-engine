#!/usr/bin/env python3
"""Check a release reviewer's detached signature and every covered candidate file."""
import argparse
import hashlib
from pathlib import Path
import re
import subprocess
import sys
import tempfile


def verify(args):
    evidence = args.evidence.resolve(strict=True)
    manifest = evidence / "SHA256SUMS"
    artifact = args.artifact
    if not re.fullmatch(r"[0-9a-fA-F]{40}|[0-9a-fA-F]{64}", args.fingerprint):
        raise ValueError("Expected the release reviewer's full primary-key fingerprint")
    with tempfile.TemporaryDirectory() as home:
        result = subprocess.run(
            ["gpg", "--no-options", "--batch", "--homedir", home, "--no-default-keyring",
             "--no-auto-key-retrieve", "--keyring", args.keyring.resolve(strict=True),
             "--status-fd", "1", "--verify", str(manifest) + ".asc", manifest],
            check=True, text=True, stdout=subprocess.PIPE)
    lines = [line.split() for line in result.stdout.splitlines()]
    valid = [line for line in lines if line[:2] == ["[GNUPG:]", "VALIDSIG"]]
    # VALIDSIG carries the signing subkey's fingerprint first and primary key last.
    if (len(valid) != 1 or valid[0][-1] != args.fingerprint.upper() or
            any(line[1] in {"EXPSIG", "EXPKEYSIG", "REVKEYSIG", "BADSIG", "ERRSIG"}
                for line in lines if len(line) > 1)):
        raise ValueError("Signature did not match the trusted, valid reviewer key")
    checked = set()
    for row in manifest.read_text().splitlines():
        match = re.fullmatch(r"([0-9a-f]{64})  ([a-zA-Z0-9_+.@~-]+)", row)
        if not match or match[2] in checked:
            raise ValueError("Invalid or duplicate manifest entry")
        digest, name = match.groups()
        path = artifact if name == artifact.name else evidence / name
        if not path.is_file() or path.is_symlink():
            raise ValueError(f"Missing regular file: {name}")
        with path.open("rb") as stream:
            value = hashlib.file_digest(stream, "sha256").hexdigest()
        if value != digest:
            raise ValueError(f"SHA-256 mismatch: {name}")
        checked.add(name)
    if not {artifact.name, "clamav.log", "payload.json", "provenance.json"} <= checked:
        raise ValueError("Missing candidate or review evidence in signed manifest")
    print(f"Verified {artifact.name} and review evidence with {args.fingerprint.upper()}")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--artifact", required=True, type=Path)
    p.add_argument("--evidence", required=True, type=Path)
    p.add_argument("--keyring", required=True, type=Path, help="independently trusted OpenPGP keyring")
    p.add_argument("--fingerprint", required=True)
    try:
        verify(p.parse_args())
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        sys.exit(str(exc))

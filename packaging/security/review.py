#!/usr/bin/env python3
"""Verify a newly built SPE package without executing its contents."""
import argparse
import datetime
import hashlib
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
# Chrome-blocked GitHub artifact 15963020331, contained tarball, and executable.
HELD = {
    "21b1a9aaa8c55ae7c39cd597df668ff1b1a205b09eacb60f0b6502cd8fb38459",
    "b5955bcab1c4680503039f3e11c7d1b3619f2909234cb44d6a38ada88188d848",
    "6d60a55eaa030c416ac5224f2b58b0ff14e47580581ce309b0c96d903282c2b5",
}
TAP_SOURCE = "f49cda0f75f326469a940d29dc647fcbfb8533d8"


def check(ok, message):
    if not ok:
        raise ValueError(message)


def output(*args):
    return subprocess.check_output(args, text=True).strip()


def git(*args):
    return output("git", "-C", ROOT, *args)


def filehash(path):
    with path.open("rb") as stream:
        sha = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(chunk)
    value = sha.hexdigest()
    check(value not in HELD, f"Held artifact digest in {path.name}")
    return value


def git_bytes(ref, path):
    return subprocess.check_output(["git", "-C", ROOT, "show", f"{ref}:{path}"])


def source_materials(ref):
    check(re.fullmatch(r"[0-9a-f]{40}", ref) and git("rev-parse", f"{ref}^{{commit}}") == ref,
          "Pass the full source commit from the build")
    check(not git("status", "--porcelain=v1", "--untracked-files=all"),
          "Use a clean committed checkout and store candidate outputs outside it")
    vendor = "third_party/nlohmann"
    lock = json.loads(git_bytes(ref, f"{vendor}/SOURCE.json"))
    for name, row in lock["files"].items():
        data = git_bytes(ref, f"{vendor}/{name}")
        check(hashlib.sha256(data).hexdigest() == row["sha256"], f"Vendored SHA-256 mismatch: {name}")
        check(git("rev-parse", f"{ref}:{vendor}/{name}") == row["git_blob"],
              f"Vendored Git identity mismatch: {name}")
    return {"commit": ref, "tree": git("rev-parse", f"{ref}^{{tree}}"),
            "commit_time": int(git("show", "-s", "--format=%ct", ref)), "nlohmann": lock}


def unpack(artifact, dest):
    if artifact.name.endswith(".deb"):
        subprocess.run(["dpkg-deb", "--raw-extract", artifact, dest], check=True)
        return []
    if artifact.name.endswith(".pkg"):
        subprocess.run(["pkgutil", "--expand-full", artifact, dest], check=True)
        return []
    check(artifact.name.endswith(".bottle.tar.gz"), "Unsupported package format")
    with tarfile.open(artifact, mode="r:gz") as archive:
        # A venv in a Homebrew keg can link into a sibling Python keg. Record
        # symlink strings without creating or traversing these links during review.
        links = []
        members = []
        names = set()
        for item in archive:
            name = Path(item.name)
            check(not name.is_absolute() and ".." not in name.parts and name not in names,
                  f"Unsafe or duplicate bottle member: {item.name}")
            names.add(name)
            check(not item.mode & 0o6000, f"Privileged bottle file: {name}")
            if item.issym():
                links.append({"path": name.as_posix(), "mode": f"{item.mode:04o}", "link": item.linkname})
            else:
                check(item.isfile() or item.isdir() or item.islnk(), f"Special bottle member: {name}")
                members.append(item)
        symlinks = {Path(link["path"]) for link in links}
        check(not any(parent in symlinks for name in names for parent in name.parents),
              "Bottle member is inside a symlinked directory")
        archive.extractall(dest, members=members, filter="data")
        return links


def inventory(root, source):
    entries = []
    identities = []
    executables = []
    for path in sorted(root.rglob("*")):
        name = path.relative_to(root).as_posix()
        mode = path.lstat().st_mode
        entry = {"path": name, "mode": f"{stat.S_IMODE(mode):04o}"}
        if stat.S_ISLNK(mode):
            entry["link"] = os.readlink(path)
        elif stat.S_ISREG(mode):
            entry["sha256"] = filehash(path)
            entry["bytes"] = path.stat().st_size
            if path.name == "BUILD-INFO":
                identities.append(path)
            if path.name == "spe" and path.parent.name == "bin" and mode & 0o111:
                executables.append(name)
        elif not stat.S_ISDIR(mode):
            raise ValueError(f"Special payload entry: {name}")
        entries.append(entry)
    check(len(identities) == 1 and len(executables) >= 1, "Missing SPE executable or ambiguous BUILD-INFO")
    info = identities[0].read_text().splitlines()
    for key in ("commit", "tree"):
        lines = [line for line in info if line.startswith(f"source_{key}=")]
        check(lines == [f"source_{key}={source[key]}"], f"Packaged source {key} mismatch")
    return entries


def save(path, data):
    path.write_text(json.dumps(data, sort_keys=True, indent=2) + "\n")


def review(args):
    artifact = args.artifact
    check(artifact.is_file() and not artifact.is_symlink(), "Expected a regular package")
    check(re.fullmatch(r"[a-zA-Z0-9_+.~@-]+", artifact.name), "Unsafe artifact name")
    source = source_materials(args.ref)
    recipe = git("rev-parse", "HEAD")
    if artifact.name.endswith(".bottle.tar.gz"):
        check(args.ref == TAP_SOURCE, "Unexpected source for the reviewed Homebrew formula")
    else:
        check(args.ref == recipe, "Package recipe and SPE source commits differ")
    original = filehash(artifact)
    args.evidence.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(prefix="spe-review-") as temp:
        payload = Path(temp) / "payload"
        links = unpack(artifact, payload)
        rows = inventory(payload, source)
        save(args.evidence / "payload.json", sorted(rows + links, key=lambda row: row["path"]))
        flags = ["--official-db-only=yes", "--fail-if-cvd-older-than=2", "--alert-exceeds-max=yes",
                 "--alert-encrypted=yes", "--max-filesize=512M", "--max-scansize=1024M",
                 "--max-files=100000", "--max-scantime=0", "--recursive=yes",
                 "--follow-dir-symlinks=0", "--follow-file-symlinks=0", "--infected"]
        if args.database:
            flags.append(f"--database={args.database.resolve()}")
        # Treat detections, scanner failures or stale definitions as release blockers.
        # Scan the unpacked bytes even if an archive parser cannot read the outer format.
        log = args.evidence / "clamav.log"
        with log.open("x") as stream:
            proc = subprocess.run(["clamscan", *flags, artifact, payload], env={**os.environ, "LC_ALL": "C"},
                                  stdout=stream, stderr=subprocess.STDOUT)
        report = log.read_text(errors="replace")
        check(proc.returncode == 0, f"ClamAV exited {proc.returncode}; see {log}")
        check(not re.search(r"\b(?:ERROR|WARNING)\b", report, flags=re.I),
              f"Scanner reported a warning/error; see {log}")
        check(re.search(r"^Infected files: 0$", report, flags=re.M) and
              re.search(r"^Scanned files: [1-9]\d*$", report, flags=re.M), "Incomplete scan report")
    materials = []
    for item in args.material:
        check(item.is_file() and not item.is_symlink() and
              re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.+@~-]*", item.name), "Invalid build material")
        target = args.evidence / ("material-" + item.name)
        check(not target.exists(), "Duplicate material name")
        # Build records are retained as text evidence on the public CI run.
        with item.open("rb") as record:
            data = record.read(2 * 1024 * 1024 + 1)
        check(len(data) <= 2 * 1024 * 1024 and b"\x00" not in data, "Expected a small text build record")
        data.decode("utf-8", errors="strict")
        target.write_bytes(data)
        materials.append({"name": item.name, "sha256": filehash(target)})
    check(filehash(artifact) == original, "Artifact changed during review")
    flags_for_version = [f"--database={args.database.resolve()}"] if args.database else []
    evidence = {"schema_version": 1, "review": "candidate malware scan and content verification",
                "subject": {"name": artifact.name, "sha256": original},
                "sources": source, "materials": materials,
                "recipe": {"commit": recipe, "tree": git("rev-parse", "HEAD^{tree}")},
                "platform": platform.platform(), "machine": platform.machine(),
                "github": {k: os.environ[k] for k in ("GITHUB_SERVER_URL", "GITHUB_REPOSITORY",
                           "GITHUB_WORKFLOW_REF", "GITHUB_WORKFLOW_SHA", "GITHUB_RUN_ID",
                           "GITHUB_RUN_ATTEMPT", "GITHUB_SHA", "ImageOS", "ImageVersion") if k in os.environ},
                "clamav": output("clamscan", *flags_for_version, "--version"), "clamav_options": flags,
                "finished_utc": datetime.datetime.now(datetime.timezone.utc).isoformat()}
    save(args.evidence / "provenance.json", evidence)
    # The checksum manifest is complete only after every check succeeds.
    hashes = [f"{original}  {artifact.name}\n"]
    hashes.extend(f"{filehash(path)}  {path.name}\n" for path in sorted(args.evidence.iterdir()))
    (args.evidence / "SHA256SUMS").write_text("".join(hashes))
    print(f"Candidate verified: {artifact.name} {original}")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--artifact", required=True, type=Path)
    p.add_argument("--ref", required=True)
    p.add_argument("--evidence", required=True, type=Path, help="new evidence directory")
    p.add_argument("--database", type=Path, help="official FreshClam database directory")
    p.add_argument("--material", action="append", type=Path, default=[], help="build dependency/provenance record")
    try:
        review(p.parse_args())
    except (OSError, ValueError, subprocess.CalledProcessError, tarfile.TarError) as exc:
        sys.exit(str(exc))

#!/bin/bash
# Use only a trusted candidate directory. Run on a disposable Mac with Homebrew.
set -euo pipefail
[[ $# == 1 && $(uname -sm) == 'Darwin arm64' ]] || { echo "Usage on Apple Silicon: $0 CANDIDATE_DIR" >&2; exit 2; }
here=$(cd "$(dirname "$0")" && pwd)
out=$(cd "$1" && pwd)
formula=SsjRaz/spe/spe
export HOMEBREW_NO_AUTO_UPDATE=1 HOMEBREW_NO_ANALYTICS=1
prefix=$(brew --prefix)
[[ "$prefix" == /opt/homebrew ]]
tap=$(brew --repository ssjraz/spe)
[[ ! -e "$tap" && ! -e "$prefix/Cellar/spe" && ! -e "$prefix/bin/spe" ]]
case "$(sw_vers -productVersion | cut -d . -f 1)" in
    15) tag=arm64_sequoia ;;
    26) tag=arm64_tahoe ;;
    *) exit 2 ;;
esac
shopt -s nullglob
archives=("$out"/*."$tag".bottle.tar.gz)
[[ ${#archives[@]} == 1 ]]
(cd "$out" && shasum --check -a 256 bottle.sha256)
# Homebrew bootstraps Git for taps where needed. This uses normal tap trust checks.
brew tap SsjRaz/spe
cp "$out/spe.rb" "$tap/Formula/spe.rb"
# Ask Homebrew to resolve the fully-qualified install before querying its cache.
# Homebrew records formula-scoped trust for this explicit install request.
brew install --dry-run --formula "$formula"
cache=$(brew --cache --bottle-tag="$tag" "$formula")
[[ -n "$cache" && "$cache" == "$(brew --cache)"/downloads/* ]]
mkdir -p "$(dirname "$cache")"
cp "${archives[0]}" "$cache"
# Normal name-based selection. This must pour on the actual OS/CPU and default Cellar.
brew install SsjRaz/spe/spe
keg=$(brew --prefix "$formula")
/usr/bin/codesign --verify --strict "$keg/bin/spe"
python="$keg/libexec/venv/bin/python3.13"
"$python" -IB "$here/check-python-layout.py" "$keg" > /dev/null
"$python" -I - "$keg" "$prefix/Cellar" <<'PY'
import json, os, shlex, shutil, sys
from pathlib import Path
import yaml
keg, cellar = map(Path, sys.argv[1:])
venv = (keg / "libexec/venv").resolve()
receipt = json.loads((keg / "INSTALL_RECEIPT.json").read_text())
assert receipt["poured_from_bottle"] and receipt["source"]["tap"] == "ssjraz/spe"
assert sys.version_info[:2] == (3, 13) and sys.version_info.micro == 18 and yaml.__version__ == "6.0.3"
assert Path(sys.prefix).resolve() == venv and sys.prefix != sys.base_prefix
assert Path(yaml.__file__).resolve().is_relative_to(venv)
managed_python = (keg / "libexec/cpython").resolve()
assert Path(sys.executable).resolve().is_relative_to(managed_python)
home = next(line.split("=", 1)[1].strip() for line in (venv / "pyvenv.cfg").read_text().splitlines()
            if line.startswith("home ="))
assert Path(home).resolve().is_relative_to(managed_python)
config = json.loads((keg / "share/spe/git-study/spe.json").read_text())
for command in [*config["build"], config["start"]]:
    assert Path(command[0]).is_absolute() and Path(command[0]).samefile(sys.executable)
roots = [keg.resolve()]
for path in keg.resolve().rglob("*"):
    if path.is_symlink():
        resolved = path.resolve(strict=True)
        assert any(resolved.is_relative_to(root) for root in roots), path
    elif path.is_file() and os.access(path, os.X_OK):
        with path.open("rb") as stream:
            header = stream.read(512)
        if not header.startswith(b"#!"):
            continue
        command = shlex.split(os.fsdecode(header.splitlines()[0][2:]))
        interpreter = Path(command[0])
        assert interpreter.is_absolute() and os.access(interpreter, os.X_OK), path
        if command[0] == "/usr/bin/env":
            assert len(command) == 2 and shutil.which(command[1], path="/usr/bin:/bin"), path
            assert command[1] not in {"git", "python", "python3"}, path
seen = set()
for dep in receipt["runtime_dependencies"]:
    name = dep["full_name"].split("/")[-1]
    dep_receipt = cellar / name / dep["pkg_version"] / "INSTALL_RECEIPT.json"
    assert json.loads(dep_receipt.read_text())["poured_from_bottle"], dep_receipt
    print("Poured dependency:", dep["full_name"], dep["pkg_version"])
    seen.add(name)
assert "git" in seen and not ({"python@3.13", "cmake"} & seen)
PY
grep -Fx 'source_commit=f49cda0f75f326469a940d29dc647fcbfb8533d8' "$keg/share/spe/BUILD-INFO"
grep -Fx 'source_tree=7d6caece6d4d0f6bf182b99f225c725f13ea8b93' "$keg/share/spe/BUILD-INFO"
grep -Fx 'python_source_commit=0d4bd512fc429e3d4eacdd113c975e161f21644d' "$keg/share/spe/BUILD-INFO"
SPE_TEST_SHIMS=1 sh "$here/../tests/installed-study.sh" "$prefix/bin/spe"

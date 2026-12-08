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
python="$keg/libexec/venv/bin/python3.13"
"$python" -I - "$keg" "$prefix/Cellar" <<'PY'
import json, sys
from pathlib import Path
import yaml
keg, cellar = map(Path, sys.argv[1:])
receipt = json.loads((keg / "INSTALL_RECEIPT.json").read_text())
assert receipt["poured_from_bottle"] and receipt["source"]["tap"] == "ssjraz/spe"
assert sys.version_info[:2] == (3, 13) and yaml.__version__ == "6.0.3"
assert Path(yaml.__file__).resolve().is_relative_to((keg / "libexec/venv").resolve())
seen = set()
for dep in receipt["runtime_dependencies"]:
    name = dep["full_name"].split("/")[-1]
    dep_receipt = cellar / name / dep["pkg_version"] / "INSTALL_RECEIPT.json"
    assert json.loads(dep_receipt.read_text())["poured_from_bottle"], dep_receipt
    print("Poured dependency:", dep["full_name"], dep["pkg_version"])
    seen.add(name)
assert {"python@3.13", "git"} <= seen and "cmake" not in seen
PY
grep -Fx 'source_commit=f49cda0f75f326469a940d29dc647fcbfb8533d8' "$keg/share/spe/BUILD-INFO"
grep -Fx 'source_tree=7d6caece6d4d0f6bf182b99f225c725f13ea8b93' "$keg/share/spe/BUILD-INFO"
brew linkage --test "$formula"
brew test "$formula"
sh "$here/../tests/installed-study.sh" "$prefix/bin/spe"

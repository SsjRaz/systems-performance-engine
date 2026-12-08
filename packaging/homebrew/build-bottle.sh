#!/bin/bash
# Build a private bottle candidate in a disposable Apple Silicon Homebrew installation.
set -euo pipefail
umask 022
[[ $# == 1 && $(uname -sm) == 'Darwin arm64' ]] || { echo "Usage on Apple Silicon: $0 EMPTY_OUTPUT_DIR" >&2; exit 2; }
major=$(sw_vers -productVersion | cut -d . -f 1)
case "$major" in 15) tag=arm64_sequoia ;; 26) tag=arm64_tahoe ;; *) exit 2 ;; esac
here=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$1"
out=$(cd "$1" && pwd)
[[ -z $(ls -A "$out") ]] || { echo "Use an empty output directory" >&2; exit 1; }
export HOMEBREW_NO_AUTO_UPDATE=1 HOMEBREW_NO_ANALYTICS=1 HOMEBREW_NO_INSTALL_CLEANUP=1
formula=SsjRaz/spe/spe
tap_ref=cb646a98275cd10684140cb4099da694ff0f7bcc
source_ref=f49cda0f75f326469a940d29dc647fcbfb8533d8
source_sha256=d495c61e40c1318e1f8c7206a0070807771106a9a36ba3061c41e55e6e047abd
[[ $(brew --prefix) == /opt/homebrew && ! -e $(brew --cellar)/spe ]]
tap=$(brew --repository ssjraz/spe)
[[ ! -e "$tap" ]] || { echo "Use a disposable machine without the SPE tap" >&2; exit 1; }
brew tap SsjRaz/spe
git -C "$tap" fetch origin "$tap_ref"
git -C "$tap" checkout --detach "$tap_ref"
[[ $(git -C "$tap" rev-parse HEAD:Formula/spe.rb) == f4f95942d7a5ee7ff0164d03348378f70fd00e84 ]]
peeled=$(git ls-remote --exit-code https://github.com/SsjRaz/systems-performance-engine.git 'refs/tags/v0.6.0-preview.1^{}')
[[ ${peeled%%[[:space:]]*} == "$source_ref" ]]
git -C "$tap" apply "$here/bottle-formula.patch"
# Fixed metadata lets reviewers reconstruct the precise tap revision in the bottle.
export GIT_AUTHOR_DATE="$(git -C "$tap" show -s --format=%cI HEAD)"
export GIT_COMMITTER_DATE="$GIT_AUTHOR_DATE"
git -C "$tap" -c user.email=noreply@github.com -c user.name='SPE Release' commit -am 'Build the preview.1 revision 1 bottle candidate'
unset GIT_AUTHOR_DATE GIT_COMMITTER_DATE

brew install --build-bottle "$formula"
source_archive=$(brew --cache --build-from-source "$formula")
[[ $(shasum -a 256 "$source_archive" | cut -d ' ' -f 1) == "$source_sha256" ]]
keg=$(brew --prefix "$formula")
file -Lb "$keg/bin/spe" | grep -Fx 'Mach-O 64-bit executable arm64'
xcrun vtool -show-build "$keg/bin/spe" | awk -v major="$major" '$1 == "minos" && ($2 == major || $2 == major ".0" || $2 == major ".0.0") {found=1} END {exit !found}'
otool -L "$keg/bin/spe" | awk 'NR > 1 && $1 !~ /^\/(usr\/lib|System\/Library)\// {print; bad=1} END {exit bad}'
codesign --verify --strict "$keg/bin/spe"
# Preserve the observed native Python dependencies as review material, including extensions.
{
    otool -L "$keg/libexec/cpython/bin/python3.13"
    find "$keg/libexec/cpython/lib/python3.13/lib-dynload" -type f -name '*.so' -exec otool -L {} +
} > "$out/private-python-linkage.txt"
awk '/^[[:space:]]/ { print $1 }' "$out/private-python-linkage.txt" | sort -u
cd "$out"
root_url=https://github.com/SsjRaz/homebrew-spe/releases/download/v0.6.0-preview.1
brew bottle --json --root-url="$root_url" "$formula"
shopt -s nullglob
archives=(*."$tag".bottle.tar.gz)
jsons=(*."$tag".bottle.json)
[[ ${#archives[@]} == 1 && ${#jsons[@]} == 1 ]]
"$keg/libexec/venv/bin/python3.13" -I - "${jsons[0]}" "${archives[0]}" "$tag" "$root_url" <<'PY'
import hashlib, json, sys
from pathlib import Path
metadata, archive = map(Path, sys.argv[1:3])
(tag, root) = sys.argv[3:]
record = json.loads(metadata.read_bytes())["ssjraz/spe/spe"]["bottle"]
assert record["root_url"] == root and set(record["tags"]) == {tag}
entry = record["tags"][tag]
assert entry["local_filename"] == archive.name
assert entry["sha256"] == hashlib.file_digest(archive.open("rb"), "sha256").hexdigest()
PY
# Generate the real stanza for the staging tap with its measured digest and cellar.
brew bottle --merge --write --no-commit "${jsons[0]}"
cp "$tap/Formula/spe.rb" spe.rb
{
    git -C "$tap" rev-parse HEAD
    brew config
    xcrun clang --version
    cmake --version
} > builder.txt
shasum -a 256 "${archives[0]}" "${jsons[0]}" spe.rb > bottle.sha256

# Leave a clean SPE starting point for the separate post-scan pour.
brew uninstall "$formula"
brew untap SsjRaz/spe

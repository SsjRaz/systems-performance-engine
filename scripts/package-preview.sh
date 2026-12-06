#!/usr/bin/env bash
# Package a native Release build made from the current checkout.
set -euo pipefail
# Package files must also be readable when the build user has a private umask.
umask 022
binary=${1:?pass the built spe executable}
out=${2:?pass an output directory}
root=$(git rev-parse --show-toplevel)
version=$("$binary" --version | awk '/^Systems Performance Engine [0-9]+\.[0-9]+\.[0-9]+$/ {print $4}')
test -n "$version"
commit=$(git -C "$root" rev-parse HEAD)
tree=$(git -C "$root" rev-parse 'HEAD^{tree}')
export SOURCE_DATE_EPOCH=$(git -C "$root" show -s --format=%ct HEAD)
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
mkdir -p "$out"

case "$(uname -s)-$(uname -m)" in
    Linux-x86_64)
        name=spe-linux-x86_64.deb
        base="$stage/linux"
        bindir="$base/usr/bin"
        docs="$base/usr/share/systems-performance-engine"
        licenses="$base/usr/share/doc/systems-performance-engine"
        mkdir -p "$base/DEBIAN"
        cat > "$base/DEBIAN/control" <<CONTROL
Package: systems-performance-engine
Version: $version~preview.1+git${commit:0:12}
Section: devel
Priority: optional
Architecture: amd64
Maintainer: Systems Performance Engine contributors <noreply@github.com>
Depends: libc6 (>= 2.39), libstdc++6 (>= 13.1), libgcc-s1, libcurl4t64, libssl3t64, ca-certificates, git, python3 (>= 3.10), python3-yaml
Description: Compare trusted application revisions with paired performance studies
CONTROL
        ;;
    Darwin-arm64)
        name=spe-macos-arm64.tar.gz
        base="$stage/spe-macos-arm64"
        bindir="$base"
        docs="$base/docs"
        licenses="$docs"
        # Reject dependencies on the hosted runner's Homebrew or build directories.
        otool -L "$binary" | awk 'NR > 1 && $1 !~ /^\/(usr\/lib|System\/Library)\// {print; bad=1} END {exit bad}'
        codesign --verify --strict "$binary"
        ;;
    *) echo "Preview packages target Linux x86-64 and macOS arm64." >&2; exit 2 ;;
esac
mkdir -p "$bindir" "$docs" "$licenses"
install -m 0755 "$binary" "$bindir/spe"
cat "$root/LICENSE" "$root/third_party/nlohmann/LICENSE.MIT" > "$licenses/copyright"
install -m 0644 "$root/docs/reports/postgresql-order-lookup.md" "$docs/example-report.md"
install -m 0644 "$root/benchmarks/evidence/automated-diagnosis-linux.tar.gz" "$docs/"
mkdir -p "$docs/git-study"
git -C "$root" archive --format=tar HEAD:examples/git-study | tar -xf - -C "$docs/git-study"
printf 'version=%s\nsource_commit=%s\nsource_tree=%s\n' "$version" "$commit" "$tree" > "$docs/BUILD-INFO"
if [[ "$name" == *.deb ]]; then
    dpkg-deb --root-owner-group --build "$base" "$out/$name"
    (cd "$out" && sha256sum "$name" > "$name.sha256")
else
    COPYFILE_DISABLE=1 tar -czf "$out/$name" -C "$stage" spe-macos-arm64
    (cd "$out" && shasum -a 256 "$name" > "$name.sha256")
fi

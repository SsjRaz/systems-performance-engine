#!/bin/bash
# Build from a clean checkout on an Apple Silicon builder. Never consume an existing SPE binary.
set -euo pipefail
umask 022
[[ $(uname -sm) == "Darwin arm64" ]] || { echo "Use an Apple Silicon macOS builder" >&2; exit 2; }
[[ $# == 1 ]] || { echo "Usage: build.sh OUTPUT_DIRECTORY" >&2; exit 2; }
root=$(git -C "$(dirname "$0")" rev-parse --show-toplevel)
test -z "$(git -C "$root" status --porcelain --untracked-files=normal)"
mkdir -p "$1"
out=$(cd "$1" && pwd -P)
test ! -e "$out/spe-arm64.pkg"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
src="$work/source"
prefix=/usr/local/libexec/spe
payload="$work/payload"
runtime="$payload$prefix"
licenses="$runtime/share/licenses"
docs="$runtime/share/spe"
commit=$(git -C "$root" rev-parse HEAD)
tree=$(git -C "$root" rev-parse 'HEAD^{tree}')
SOURCE_DATE_EPOCH=$(git -C "$root" show -s --format=%ct HEAD)
export SOURCE_DATE_EPOCH MACOSX_DEPLOYMENT_TARGET=15.0
mkdir -p "$src" "$runtime/bin" "$licenses" "$docs" "$payload/usr/local/bin"
git -C "$root" archive "$commit" | tar -xf - -C "$src"
recipe="$src/packaging/macos"
cmake=$(command -v cmake)
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
unset CMAKE_PREFIX_PATH CPATH LIBRARY_PATH PKG_CONFIG_PATH CPPFLAGS CXXFLAGS CFLAGS LDFLAGS PYTHONPATH PYTHONHOME
export SDKROOT
SDKROOT=$(xcrun --sdk macosx --show-sdk-path)
jobs=$(sysctl -n hw.activecpu)
cd "$work"
while read -r digest archive url; do
    curl --fail --silent --show-error --location --retry 2 --proto '=https' --proto-redir '=https' "$url" -o "$archive"
    printf '%s  %s\n' "$digest" "$archive" | shasum -a 256 --check --status
    mkdir "${archive%.tar.gz}"
    tar -xzf "$archive" --strip-components=1 -C "${archive%.tar.gz}"
done < "$recipe/sources.lock"
printf '%s  %s\n' aaf127c04cb31c406e5b04a63f1ae89369fccde6d8fa7cdda1ed4f32dfc5de63 "$src/third_party/nlohmann/include/nlohmann/json.hpp" | shasum -a 256 --check --status

# The library and binary embed only the final private prefix, never a Homebrew interpreter.
(
    cd cpython-3.13.18
    ./configure --prefix="$prefix" --without-static-libpython --disable-test-modules --with-ensurepip=no
    make -j"$jobs"
    make altinstall DESTDIR="$work/py-stage"
)
python_root="$work/py-stage$prefix"
install -m 0755 "$python_root/bin/python3.13" "$runtime/bin/"
mkdir -p "$runtime/lib"
cp -R "$python_root/lib/python3.13" "$runtime/lib/"
stdlib="$runtime/lib/python3.13"
# The driver never installs Python packages. Omit the bundled pip wheel and development files.
rm -rf "$stdlib/ensurepip" "$stdlib/idlelib" "$stdlib/tkinter" "$stdlib"/config-3.13-*
find "$stdlib" -type d -name __pycache__ -prune -exec rm -rf {} +
mkdir -p "$stdlib/site-packages"
cp -R pyyaml-6.0.3/lib/yaml "$stdlib/site-packages/"
"$runtime/bin/python3.13" -I -B -c 'import hashlib, http.server, json, socket, subprocess, yaml, zipapp, zlib; assert yaml.__version__ == "6.0.3" and not yaml.__with_libyaml__'
mkdir -p "$licenses/CPython"
cp cpython-3.13.18/LICENSE cpython-3.13.18/Doc/license.rst "$licenses/CPython/"
cp cpython-3.13.18/Modules/expat/COPYING "$licenses/CPython/expat"
sed -n '1,/^ \*\//p' cpython-3.13.18/Modules/_hacl/Hacl_Hash_SHA2.c > "$licenses/CPython/HACL"
sed -n '1,/^ \*\//p' cpython-3.13.18/Modules/_decimal/libmpdec/mpdecimal.h > "$licenses/CPython/libmpdec"
cp pyyaml-6.0.3/LICENSE "$licenses/PyYAML"

# SPE uses local clones/worktrees. Keep Git private; application commands keep their original PATH.
make -C git-2.56.1 -j"$jobs" prefix="$prefix" CC=clang NO_RUST=1 NO_HOMEBREW=1 NO_FINK=1 NO_DARWIN_PORTS=1 \
    NO_GETTEXT=1 NO_TCLTK=1 NO_PERL=1 NO_CURL=1 NO_EXPAT=1 NO_OPENSSL=1 git
install -m 0755 git-2.56.1/git "$runtime/bin/"
mkdir -p "$runtime/share/git-core/templates" "$runtime/libexec/git-core"
# Git prepends its own exec directory when invoking nested worktree/reset commands.
ln -s ../../bin/git "$runtime/libexec/git-core/git"
ln -s ../../bin/git "$runtime/libexec/git-core/git-upload-pack"
test "$("$runtime/bin/git" --version)" = 'git version 2.56.1'
cp git-2.56.1/COPYING "$licenses/Git"
# Ship Git's exact corresponding source and the build recipe with every package.
mkdir -p "$runtime/share/sources"
cp git-2.56.1.tar.gz "$recipe/build.sh" "$recipe/sources.lock" "$runtime/share/sources/"

build_spe() {
    "$cmake" -S "$1" -B "$2" -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF \
        -DSPE_SOURCE_REVISION="$commit" -DSPE_GIT_EXECUTABLE="$prefix/bin/git" \
        -DSPE_PYTHON_EXECUTABLE="$prefix/bin/python3.13" -DCMAKE_OSX_ARCHITECTURES=arm64 \
        -DCMAKE_OSX_DEPLOYMENT_TARGET=15.0 -DCMAKE_OSX_SYSROOT="$SDKROOT" \
        -DCURL_NO_CURL_CMAKE=ON -DCURL_INCLUDE_DIR="$SDKROOT/usr/include" -DCURL_LIBRARY="$SDKROOT/usr/lib/libcurl.tbd"
    "$cmake" --build "$2" --target spe --parallel "$jobs"
}
build_spe "$src" "$work/build"
mkdir "$work/rebuild-source"
git -C "$root" archive "$commit" | tar -xf - -C "$work/rebuild-source"
build_spe "$work/rebuild-source" "$work/rebuild"
cmp "$work/build/spe" "$work/rebuild/spe"
(cd "$work/build" && shasum -a 256 spe) > "$out/native-pre-signing.sha256"
install -m 0755 "$work/build/spe" "$runtime/bin/spe"
ln -s ../libexec/spe/bin/spe "$payload/usr/local/bin/spe"
version=$("$runtime/bin/spe" --version | awk '/^Systems Performance Engine [0-9]+\.[0-9]+\.[0-9]+$/ {print $4}')
test -n "$version"
cp "$src/LICENSE" "$licenses/SPE"
cp "$src/third_party/nlohmann/LICENSE.MIT" "$licenses/nlohmann-json"
cp -R "$src/examples/git-study" "$docs/git-study"
# The shipped demo is a Python application. It can use the bundled interpreter too.
sed -i '' 's|"python3"|"/usr/local/libexec/spe/bin/python3.13"|g' "$docs/git-study/spe.json"
cp "$src/benchmarks/evidence/automated-diagnosis-linux.tar.gz" "$docs/"
printf 'version=%s\nsource_commit=%s\nsource_tree=%s\n' "$version" "$commit" "$tree" > "$docs/BUILD-INFO"
sign_args=()
code_sign_args=()
if [[ -n ${SPE_APPLICATION_IDENTITY:-} || -n ${SPE_INSTALLER_IDENTITY:-} || -n ${SPE_TEAM_ID:-} ]]; then
    : "${SPE_APPLICATION_IDENTITY:?set Developer ID Application identity}"
    : "${SPE_INSTALLER_IDENTITY:?set Developer ID Installer identity}"
    : "${SPE_TEAM_ID:?set Apple Developer Team ID}"
    [[ $SPE_APPLICATION_IDENTITY == "Developer ID Application: "* && $SPE_APPLICATION_IDENTITY == *" ($SPE_TEAM_ID)" ]]
    [[ $SPE_INSTALLER_IDENTITY == "Developer ID Installer: "* && $SPE_INSTALLER_IDENTITY == *" ($SPE_TEAM_ID)" ]]
    code_sign_args=(--sign)
    sign_args=(--sign "$SPE_INSTALLER_IDENTITY" --timestamp)
fi
"$runtime/bin/python3.13" -I -B "$recipe/audit.py" "$payload" ${code_sign_args[@]+"${code_sign_args[@]}"}
pkgbuild --root "$payload" --install-location / --ownership recommended \
    --identifier com.github.ssjraz.spe --version "$version.$SOURCE_DATE_EPOCH" "$work/component.pkg"
# Bash 3 on macOS treats expansion of empty arrays as unbound with nounset.
productbuild --distribution "$recipe/distribution.xml" --package-path "$work" \
    ${sign_args[@]+"${sign_args[@]}"} "$work/spe-arm64.pkg"
if [[ -n ${SPE_INSTALLER_IDENTITY:-} ]]; then
    "$recipe/verify-package.sh" "$work/spe-arm64.pkg"
fi
(
    cat "$docs/BUILD-INFO" "$recipe/sources.lock"
    "$cmake" --version
    xcrun clang --version
    xcrun --sdk macosx --show-sdk-build-version
    sw_vers
) > "$out/build-info.txt"
cp "$work/spe-arm64.pkg" "$out/spe-arm64.pkg"
(cd "$out" && shasum -a 256 spe-arm64.pkg > spe-arm64.pkg.sha256)

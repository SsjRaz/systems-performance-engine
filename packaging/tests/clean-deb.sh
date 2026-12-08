#!/bin/sh
# Run as root inside a disposable clean native amd64 Ubuntu/Debian guest.
set -eu
test "$#" -eq 1 || { echo "usage: $0 /absolute/path/to/candidate.deb" >&2; exit 2; }
case "$1" in /*.deb) package=$1 ;; *) exit 2 ;; esac
test "$(id -u)" = 0
test "$(uname -m)" = x86_64
test "$(dpkg --print-architecture)" = amd64
. /etc/os-release
case "$ID/$VERSION_ID" in ubuntu/24.04|debian/13) ;; *) echo "Unsupported test guest: $ID $VERSION_ID" >&2; exit 1 ;; esac
no_toolchain() {
    for tool in cc gcc g++ c++ clang clang++ cmake; do
        if command -v "$tool" >/dev/null; then echo "Unexpected build tool: $tool" >&2; exit 1; fi
    done
}
no_toolchain
name=$(dpkg-deb -f "$package" Package)
test "$name" = systems-performance-engine
if command -v spe >/dev/null || [ -e /usr/share/systems-performance-engine ]; then
    echo 'Guest already contains SPE' >&2; exit 1
fi
checks=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
apt-get update
DEBIAN_FRONTEND=noninteractive apt-get install --no-install-recommends -y "$package"
test "$(command -v spe)" = /usr/bin/spe
no_toolchain
# Mounts can have the builder's private umask. Copy just the two test files
# into a traversable directory owned by the test administrator.
kit=$(mktemp -d)
trap 'rm -rf "$kit"' EXIT
suite=$checks/../../tests/preview_install.py
if [ ! -f "$suite" ]; then suite=$checks/preview_install.py; fi
install -m 0644 "$suite" "$kit/preview_install.py"
install -m 0755 "$checks/installed-study.sh" "$kit/installed-study.sh"
chmod 0755 "$kit"
runuser -u nobody -- sh "$kit/installed-study.sh" /usr/bin/spe
apt-get purge -y "$name"
test ! -e /usr/bin/spe
test ! -e /usr/share/systems-performance-engine
no_toolchain

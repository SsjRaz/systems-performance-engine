#!/usr/bin/env bash
# Install the reviewed candidate on a fresh native runtime image of the same OS.
set -euo pipefail
if [[ $# != 2 ]]; then
    echo "usage: $0 {ubuntu-24.04|debian-13} BUILD_OUTPUT_DIR" >&2
    exit 2
fi
root=$(git -C "$(dirname "$0")" rev-parse --show-toplevel)
source "$root/packaging/linux/images.sh"
image=$(base_image "$1")
out=$(realpath "$2")
(cd "$out" && sha256sum --strict -c SHA256SUMS)
grep -Fx "base=$image" "$out/build-inputs.txt"
packages=("$out"/*.deb)
[[ ${#packages[@]} == 1 && -f ${packages[0]} ]]
kit=$(mktemp -d)
trap 'rm -rf "$kit"' EXIT
# Docker can map the host account to root. The study runs as nobody.
install -m 0644 "$root/packaging/tests/installed-study.sh" "$root/packaging/tests/clean-deb.sh" \
    "$root/tests/preview_install.py" "$kit/"
chmod 0755 "$kit"
docker run --rm --platform linux/amd64 \
    --mount "type=bind,src=${packages[0]},dst=/candidate.deb,readonly" \
    --mount "type=bind,src=$kit,dst=/checks,readonly" \
    "$image" sh /checks/clean-deb.sh /candidate.deb

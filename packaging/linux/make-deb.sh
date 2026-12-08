#!/usr/bin/env bash
# Inside the digest-pinned, offline Linux builder, with /src from git archive.
set -euo pipefail
umask 022
cd /src
commit=${1:?missing source commit}
tree=${2:?missing source tree}
export SOURCE_DATE_EPOCH=${3:?missing commit timestamp}
export LC_ALL=C TZ=UTC
test "$(dpkg --print-architecture)" = amd64
python3 - <<'PY'
import hashlib, json
from pathlib import Path
vendor = Path("third_party/nlohmann")
for file, metadata in json.loads((vendor / "SOURCE.json").read_bytes())["files"].items():
    if hashlib.sha256((vendor / file).read_bytes()).hexdigest() != metadata["sha256"]:
        raise SystemExit(f"Vendored dependency checksum mismatch: {file}")
PY
export DEB_BUILD_MAINT_OPTIONS=hardening=+all
export CXXFLAGS="$(dpkg-buildflags --get CPPFLAGS) $(dpkg-buildflags --get CXXFLAGS)"
export LDFLAGS="$(dpkg-buildflags --get LDFLAGS)"
multiarch=$(dpkg-architecture -qDEB_HOST_MULTIARCH)
cmake -S . -B /build -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF \
    -DSPE_SOURCE_REVISION="$commit" -DSPE_PYTHON_EXECUTABLE=/usr/bin/python3 -DSPE_GIT_EXECUTABLE=/usr/bin/git \
    -DCURL_NO_CURL_CMAKE=ON -DCURL_LIBRARY="/usr/lib/$multiarch/libcurl.so" \
    -DCURL_INCLUDE_DIR="/usr/include/$multiarch"
cmake --build /build --parallel 2 --target spe
base=/pkg
share="$base/usr/share/systems-performance-engine"
docs="$base/usr/share/doc/systems-performance-engine"
mkdir -p "$base/DEBIAN" "$base/usr/bin" "$share" "$docs"
install -m 0755 /build/spe "$base/usr/bin/spe"
strip --strip-unneeded "$base/usr/bin/spe"
# dpkg resolves versioned runtime ABI dependencies from the freshly built ELF.
mkdir -p /build/debian
cat > /build/debian/control <<'CONTROL'
Source: systems-performance-engine
Section: utils
Priority: optional
Maintainer: Systems Performance Engine contributors <noreply@github.com>

Package: systems-performance-engine
Architecture: amd64
Description: Compare application revisions using paired performance studies
CONTROL
shlibs=$(cd /build && dpkg-shlibdeps -O -e"$base/usr/bin/spe")
[[ $shlibs == shlibs:Depends=* ]]
version=$(/build/spe --version | sed -nE 's/^Systems Performance Engine ([0-9]+\.[0-9]+\.[0-9]+)$/\1/p')
test -n "$version"
source /etc/os-release
package_version="$version~preview.1+git$SOURCE_DATE_EPOCH.${commit:0:12}-1${VERSION_CODENAME}"
cat > "$base/DEBIAN/control" <<CONTROL
Package: systems-performance-engine
Version: $package_version
Section: utils
Priority: optional
Architecture: amd64
Maintainer: Systems Performance Engine contributors <noreply@github.com>
Depends: ${shlibs#shlibs:Depends=}, ca-certificates, git, python3 (>= 3.10), python3-yaml
Description: Compare application revisions using paired performance studies
CONTROL
cat LICENSE third_party/nlohmann/LICENSE.MIT > "$docs/copyright"
cp -R examples/git-study "$share/"
install -m 0644 docs/reports/postgresql-order-lookup.md "$share/example-report.md"
install -m 0644 benchmarks/evidence/automated-diagnosis-linux.tar.gz "$share/"
printf 'version=%s\nsource_commit=%s\nsource_tree=%s\n' "$version" "$commit" "$tree" > "$share/BUILD-INFO"
find "$base" -exec touch -h -d "@$SOURCE_DATE_EPOCH" {} +
dpkg-deb --root-owner-group --threads-max=1 -Zxz --build "$base" "/output/systems-performance-engine_${package_version}_amd64.deb"
dpkg-query -W -f='${binary:Package}\t${Version}\n' | sort > /output/build-packages.tsv
sha256sum /var/lib/apt/lists/*InRelease > /output/apt-indexes.sha256

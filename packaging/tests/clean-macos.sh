#!/bin/sh
# Run inside a fresh Apple Silicon guest, logged in as an ordinary admin user.
set -eu
usage() {
    echo "usage: $0 EXACT_OS_VERSION pkg /absolute/candidate.pkg EXPECTED_SHA256" >&2
    echo "       $0 EXACT_OS_VERSION bottle /absolute/verified-bottle-directory" >&2
    exit 2
}
[ "$#" -ge 3 ] || usage
version=$1
kind=$2
artifact=$3
case "$kind:$#" in pkg:4|bottle:3) ;; *) usage ;; esac
case "$artifact" in /*) ;; *) usage ;; esac
case "$version" in 15.*|26.*) ;; *) usage ;; esac
test "$(id -u)" != 0
test "$(uname -s)" = Darwin
test "$(uname -m)" = arm64
test "$(sw_vers -productVersion)" = "$version"
sw_vers
no_toolchain() {
    if xcode-select -p 2>/dev/null || [ -d /Library/Developer/CommandLineTools ]; then
        echo "Guest already has Apple developer tools" >&2; exit 1
    fi
    for xcode in /Applications/Xcode*.app /Applications/Xcode*/Contents/Developer; do
        test ! -e "$xcode" || { echo "Found Xcode at $xcode" >&2; exit 1; }
    done
    receipts=$(pkgutil --pkgs)
    if echo "$receipts" | grep -Eiq 'com\.apple\.pkg\.(CLTools|DeveloperToolsCLI)'; then
        echo "Found an Apple developer-tools receipt" >&2; exit 1
    fi
    # Factory /usr/bin compiler shims can offer to install CLT when invoked.
    # Check their paths without invoking them. xcode-select and receipts above
    # distinguish the shims on a fresh guest from an installed toolchain.
    for tool in clang clang++ cc c++ gcc g++ cmake; do
        path=$(command -v "$tool" || true)
        case "$path" in ''|/usr/bin/*) ;; *) echo "Found build tool $path" >&2; exit 1 ;; esac
    done
    test -z "$(command -v cmake || true)"
    test "$(sw_vers -productVersion)" = "$version"
    spctl --status | grep -Fx 'assessments enabled'
}
no_toolchain
if command -v spe >/dev/null || [ -e /usr/local/libexec/spe ]; then
    echo "SPE is already present in this guest" >&2; exit 1
fi
checks=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
if [ "$kind" = pkg ]; then
    if pkgutil --pkg-info com.github.ssjraz.spe >/dev/null 2>&1; then
        echo "SPE receipt is already present" >&2; exit 1
    fi
    # An independent retail installation, without Brew or supplemental runtimes.
    test ! -e /opt/homebrew && test ! -e /usr/local/Homebrew || exit 1
    for tool in git python3; do
        path=$(command -v "$tool" || true)
        case "$path" in ''|/usr/bin/*) ;; *) echo "Found supplemental $tool at $path" >&2; exit 1 ;; esac
    done
    digest=$(shasum -a 256 "$artifact")
    test "${digest%% *}" = "$4"
    pkgutil --check-signature "$artifact"
    spctl --assess --type install --verbose=4 "$artifact"
    sudo /usr/sbin/installer -pkg "$artifact" -target /
    pkgutil --pkg-info com.github.ssjraz.spe
    test "$(command -v spe)" = /usr/local/bin/spe
    sh "$checks/installed-study.sh" /usr/local/bin/spe
else
    test "$(brew --prefix)" = /opt/homebrew
    bash "$checks/../homebrew/pour-bottle.sh" "$artifact"
fi
no_toolchain
printf 'Validated %s installation and study on clean arm64 macOS %s (%s)\n' "$kind" "$version" "$(sw_vers -buildVersion)"

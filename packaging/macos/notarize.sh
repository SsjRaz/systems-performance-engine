#!/bin/bash
# Explicit post-review operation on a signing Mac; submits only the reviewed signed installer.
set -euo pipefail
[[ $# == 3 ]] || { echo "Usage: notarize.sh SIGNED_PACKAGE REVIEWED_SHA256 KEYCHAIN_PROFILE" >&2; exit 2; }
: "${SPE_INSTALLER_IDENTITY:?set the expected Developer ID Installer identity}"
: "${SPE_TEAM_ID:?set the expected Developer Team ID}"
[[ $SPE_INSTALLER_IDENTITY == "Developer ID Installer: "* && $SPE_INSTALLER_IDENTITY == *" ($SPE_TEAM_ID)" ]]
pkg=$(cd "$(dirname "$1")" && pwd -P)/$(basename "$1")
test -f "$pkg"
[[ $2 =~ ^[0-9a-f]{64}$ ]]
recipe=$(cd "$(dirname "$0")" && pwd -P)
result="$(dirname "$pkg")/notarized"
mkdir -m 0700 "$result"
cp "$pkg" "$result/spe-arm64.pkg"
cd "$result"
test "$(shasum -a 256 spe-arm64.pkg | awk '{print $1}')" = "$2"
"$recipe/verify-package.sh" "$PWD/spe-arm64.pkg"
xcrun notarytool submit spe-arm64.pkg --keychain-profile "$3" --wait --output-format plist > notarization.plist
ticket=$(plutil -extract id raw -o - notarization.plist)
xcrun notarytool log "$ticket" --keychain-profile "$3" notary-log.json
test "$(plutil -extract status raw -o - notarization.plist)" = Accepted
xcrun stapler staple spe-arm64.pkg
xcrun stapler validate spe-arm64.pkg
"$recipe/verify-package.sh" "$PWD/spe-arm64.pkg"
spctl --assess --type install --verbose=4 spe-arm64.pkg
shasum -a 256 spe-arm64.pkg > spe-arm64.pkg.sha256

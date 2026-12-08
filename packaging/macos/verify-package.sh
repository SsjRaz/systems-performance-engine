#!/bin/bash
# Verify the flat installer's signer and every nested code object after transport.
set -euo pipefail
[[ $# == 1 ]] || { echo "Usage: verify-package.sh SIGNED_PACKAGE" >&2; exit 2; }
: "${SPE_APPLICATION_IDENTITY:?expected Developer ID Application identity}"
: "${SPE_INSTALLER_IDENTITY:?expected Developer ID Installer identity}"
: "${SPE_TEAM_ID:?expected Apple Developer Team ID}"
[[ $SPE_TEAM_ID =~ ^[A-Z0-9]{10}$ ]]
[[ $SPE_APPLICATION_IDENTITY == "Developer ID Application: "* && $SPE_APPLICATION_IDENTITY == *" ($SPE_TEAM_ID)" ]]
[[ $SPE_INSTALLER_IDENTITY == "Developer ID Installer: "* && $SPE_INSTALLER_IDENTITY == *" ($SPE_TEAM_ID)" ]]
recipe=$(cd "$(dirname "$0")" && pwd -P)
temp=$(mktemp -d)
trap 'rm -rf "$temp"' EXIT
pkgutil --check-signature "$1" > "$temp/signature"
awk -v expected="$SPE_INSTALLER_IDENTITY" '/^[[:space:]]*1\./ {sub(/^[[:space:]]*1\.[[:space:]]*/, ""); if ($0 == expected) ok=1} END {exit !ok}' "$temp/signature"
pkgutil --expand-full "$1" "$temp/expanded"
component="$temp/expanded/component.pkg"
test "$(find "$temp/expanded" -type d -name '*.pkg' -print)" = "$component"
test "$(find "$component" -name Payload -print)" = "$component/Payload"
test ! -e "$component/Scripts"
# Use the builder's trusted interpreter, leaving the expanded package entirely unexecuted.
/usr/bin/python3 -I -B "$recipe/audit.py" "$component/Payload"

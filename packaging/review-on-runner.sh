#!/usr/bin/env bash
# Run on a disposable GitHub-hosted builder. The results describe these bytes only.
set -euo pipefail
test "$#" -eq 2
source_commit=$1
artifact=$2
test -f "$artifact"
temp=${RUNNER_TEMP:?requires a disposable runner temp directory}
database=$(mktemp -d "$temp/clamav-db.XXXXXX")
case "$(uname -s)" in
    Darwin) brew install clamav ;;
    Linux)
        sudo apt-get update
        sudo apt-get install --yes --no-install-recommends clamav clamav-freshclam
        ;;
    *) exit 2 ;;
esac
cat > "$database/freshclam.conf" <<CONF
DatabaseDirectory $database
DatabaseMirror database.clamav.net
CONF
freshclam --config-file="$database/freshclam.conf"
args=()
for material in "$(dirname "$artifact")"/*.txt "$(dirname "$artifact")"/*.json \
                "$(dirname "$artifact")"/*.tsv "$(dirname "$artifact")"/*.sha256 \
                "$(dirname "$artifact")"/*.rb; do
    if [[ -f "$material" ]]; then args+=(--material "$material"); fi
done
python3 packaging/security/review.py --ref "$source_commit" --artifact "$artifact" \
    --evidence "$temp/security-review" --database "$database" \
    ${args[@]+"${args[@]}"}
cat "$temp/security-review/SHA256SUMS"

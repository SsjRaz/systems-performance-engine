#!/usr/bin/env bash
# Run on a disposable GitHub-hosted builder. The results describe these bytes only.
set -euo pipefail
test "$#" -eq 2
source_commit=$1
artifact=$2
test -f "$artifact"
temp=${RUNNER_TEMP:?requires a disposable runner temp directory}
case "$(uname -s)" in
    Darwin)
        brew install clamav
        database=$(mktemp -d "$temp/clamav-db.XXXXXX")
        printf 'DatabaseDirectory %s\nDatabaseMirror database.clamav.net\n' "$database" > "$database/freshclam.conf"
        freshclam --config-file="$database/freshclam.conf"
        ;;
    Linux)
        sudo apt-get update
        sudo apt-get install --yes --no-install-recommends clamav clamav-freshclam
        # Use the Ubuntu service's standard configuration and confined database path.
        sudo systemctl stop clamav-freshclam.service
        sudo freshclam
        database=/var/lib/clamav
        ;;
    *) exit 2 ;;
esac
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

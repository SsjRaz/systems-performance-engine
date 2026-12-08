#!/usr/bin/env bash
# Run from the repository root. Seed only a disposable CI builder.
set -euo pipefail
mode=${1:?expected prepare or seed}
dir=${2:?expected a directory for the repository snapshot}
shift 2
fixture=examples/compose-study
image=$(awk 'NR == 1 && $1 == "FROM" {print $2}' "$fixture/Dockerfile")
[[ $image =~ ^maven:[^[:space:]]+@sha256:[0-9a-f]{64}$ ]]
build=(docker build -f .github/ci/compose-maven.Dockerfile --build-arg "MAVEN_IMAGE=$image")
case $mode in
    prepare)
        mkdir -p "$dir"
        "${build[@]}" "$@" --target export --output "type=local,dest=$dir" "$fixture"
        ;;
    seed)
        test -s "$dir/repository.tar.gz"
        "${build[@]}" --no-cache --network=none --target seed --output type=cacheonly "$dir"
        ;;
    *) echo "expected prepare or seed" >&2; exit 2 ;;
esac

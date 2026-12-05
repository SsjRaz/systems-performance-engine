#!/bin/sh
# The public fixture uses released Maven artifacts. Recheck negative entries in the
# shared BuildKit cache without discarding successful dependency downloads.
set -u
log=$(mktemp)
trap 'rm -f "$log"' EXIT

build() {
    mvn -U -B -ntp -DskipTests package
}

if build >"$log" 2>&1; then
    cat "$log"
    exit 0
else
    status=$?
    cat "$log"
fi

# CI has observed both HTTP 429 and a temporary missing response for this exact
# published parent. A different missing artifact or a compiler error stays failed.
central='https://repo\.maven\.apache\.org/maven2/?'
parent='org\.springframework\.boot:spring-boot-starter-parent:pom:3\.5\.8'
dependency_error="Could not transfer artifact .* from/to central \($central\): status code: (429|503)(,| |$)|Could not find artifact $parent in central \($central\)"
if grep '^\[ERROR\]' "$log" | grep -Eq "$dependency_error"; then
    echo 'Retrying Maven Central once after a dependency resolution failure.' >&2
    sleep 5
    build
    exit $?
fi
exit "$status"

#!/bin/sh
# The public fixture uses released Maven artifacts. Recheck negative entries in the
# shared BuildKit cache without discarding successful dependency downloads.
set -u
log=$(mktemp)
mirror="$log.settings"
trap 'rm -f "$log" "$mirror"' EXIT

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
    if [ "${SPE_CI_CENTRAL_MIRROR:-0}" = 1 ]; then
        # Google's read-only Maven Central mirror is used only by cold CI preparation.
        # Only the confirmed resolution failures above enter this second attempt.
        cat >"$mirror" <<'SETTINGS'
<settings><mirrors><mirror><id>central-google</id><mirrorOf>central</mirrorOf>
<url>https://maven-central.storage-download.googleapis.com/maven2/</url></mirror></mirrors></settings>
SETTINGS
        echo 'Using the Google-hosted Maven Central mirror for the final attempt.' >&2
        mvn --settings "$mirror" --strict-checksums -U -B -ntp -DskipTests package
    else
        build
    fi
    exit $?
fi
exit "$status"

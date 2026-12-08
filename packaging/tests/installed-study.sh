#!/bin/sh
# Use package tools for preparing the trusted fixture, without changing SPE's PATH.
set -eu
test "$#" -eq 1 || { echo "usage: $0 /absolute/path/to/installed/spe" >&2; exit 2; }
spe=$1
case "$spe" in
    /usr/bin/spe)
        python=/usr/bin/python3
        git=/usr/bin/git
        data=/usr/share/systems-performance-engine ;;
    /usr/local/bin/spe)
        python=/usr/local/libexec/spe/bin/python3.13
        git=/usr/local/libexec/spe/bin/git
        data=/usr/local/libexec/spe/share/spe ;;
    /*)
        prefix=$(brew --prefix)
        test "$spe" = "$prefix/bin/spe"
        keg=$(brew --prefix spe)
        python=$keg/libexec/venv/bin/python3.13
        git=$(brew --prefix git)/bin/git
        data=$keg/share/spe ;;
    *) echo "Expected an absolute installed SPE path" >&2; exit 2 ;;
esac
test -x "$spe" && test -x "$git" && test -x "$python" || exit 1
checks=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
suite=$checks/../../tests/preview_install.py
if [ ! -f "$suite" ]; then suite=$checks/preview_install.py; fi  # Copied clean-VM test kit.
set -- "$python" -I "$suite" "$data" --spe "$spe" --git "$git" --two-revisions
if [ "${SPE_TEST_SHIMS:-0}" = 1 ]; then
    # Hosted standalone smoke only: detect any subprocess which silently used
    # the developer image's Git or Python, even if a later fallback succeeds.
    test "$spe" = /usr/local/bin/spe
    shadow=$(mktemp -d)
    trap 'rm -rf "$shadow"' EXIT
    for name in git python3; do
        cat > "$shadow/$name" <<'CHECK'
#!/bin/sh
printf '%s\n' "$0" >> "${0%/*}/attempts"
exit 127
CHECK
        chmod 0755 "$shadow/$name"
    done
    status=0
    PATH="$shadow:$PATH" "$@" || status=$?
    if [ -f "$shadow/attempts" ]; then
        echo "The package invoked a developer-image tool through PATH:" >&2
        cat "$shadow/attempts" >&2
        exit 1
    fi
    exit "$status"
fi
exec "$@"

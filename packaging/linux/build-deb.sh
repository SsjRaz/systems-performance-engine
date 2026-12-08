#!/usr/bin/env bash
# Build two independent candidates from a committed tree and the same builder.
set -euo pipefail
umask 022
if [[ $# -lt 3 || $# -gt 4 || ! $2 =~ ^[0-9a-f]{40}$ ]]; then
    echo "usage: $0 {ubuntu-24.04|debian-13} FULL_COMMIT NEW_OUTPUT_DIR [LOCAL_BUILDER_IMAGE_ID]" >&2
    exit 2
fi
target=$1
commit=$2
root=$(git -C "$(dirname "$0")" rev-parse --show-toplevel)
test "$(git -C "$root" rev-parse --verify "$commit^{commit}")" = "$commit"
output=$(realpath -m "$3")
if [[ -e $output ]]; then echo "Output path already exists: $output" >&2; exit 2; fi
mkdir -p "$(dirname "$output")"
work=$(mktemp -d)
result=$(mktemp -d "$(dirname "$output")/.spe-deb.XXXXXX")
trap 'rm -rf "$work" "$result"' EXIT
tree=$(git -C "$root" rev-parse "$commit^{tree}")
epoch=$(git -C "$root" show -s --format=%ct "$commit")
git -C "$root" archive --format=tar "$commit" > "$work/source.tar"
tar -xf "$work/source.tar" -C "$work" packaging/linux/Dockerfile packaging/linux/images.sh
source "$work/packaging/linux/images.sh"
base=$(base_image "$target")
recipe=$(sha256sum "$work/packaging/linux/Dockerfile" | cut -d ' ' -f 1)
if [[ $# == 4 ]]; then
    builder=$4
    [[ $builder =~ ^sha256:[0-9a-f]{64}$ ]] || { echo "Expected an immutable image ID from build-inputs.txt" >&2; exit 2; }
else
    docker build --platform linux/amd64 --iidfile "$work/iid" --build-arg "BASE_IMAGE=$base" \
        --label "org.opencontainers.image.base.name=$base" --label "spe.builder.recipe=$recipe" \
        - < "$work/packaging/linux/Dockerfile"
    builder=$(cat "$work/iid")
fi
# An independent rebuild can use a retained builder even after apt mirrors change.
test "$(docker image inspect --format '{{.Id}} {{.Os}}/{{.Architecture}}' "$builder")" = "$builder linux/amd64"
test "$(docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.base.name"}}' "$builder")" = "$base"
test "$(docker image inspect --format '{{index .Config.Labels "spe.builder.recipe"}}' "$builder")" = "$recipe"
for pass in 1 2; do
    mkdir "$result/$pass"
    # Host file ownership must work on both rootful and rootless Docker.
    chmod 0777 "$result/$pass"
    docker run --rm --network none --platform linux/amd64 \
        --mount "type=bind,src=$work/source.tar,dst=/input/source.tar,readonly" \
        --mount "type=bind,src=$result/$pass,dst=/output" \
        "$builder" bash -euc '
            test "$(git get-tar-commit-id < /input/source.tar)" = "$1"
            mkdir /src
            tar -xf /input/source.tar -C /src
            cd /src
            exec packaging/linux/make-deb.sh "$@"' bash "$commit" "$tree" "$epoch"
done
first=("$result"/1/*.deb)
[[ ${#first[@]} == 1 && -f ${first[0]} ]]
name=$(basename "${first[0]}")
cmp "$result/1/$name" "$result/2/$name"
cmp "$result/1/build-packages.tsv" "$result/2/build-packages.tsv"
cmp "$result/1/apt-indexes.sha256" "$result/2/apt-indexes.sha256"
mv "$result"/1/* "$result/"
rm -r "$result/1" "$result/2"
(
    cd "$result"
    printf 'source_commit=%s\nsource_tree=%s\nsource_date_epoch=%s\nbase=%s\nbuilder=%s\n' "$commit" "$tree" "$epoch" "$base" "$builder" > build-inputs.txt
    sha256sum "$name" build-inputs.txt build-packages.tsv apt-indexes.sha256 > SHA256SUMS
)
mv -T "$result" "$output"

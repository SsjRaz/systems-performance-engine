# Native Debian packages

Build an amd64 candidate twice from the same full source commit and test the resulting local package. Use `debian-13` or `ubuntu-24.04` as the target. Docker and Git are builder tools.

```sh
commit=$(git rev-parse HEAD)
packaging/linux/build-deb.sh debian-13 "$commit" /tmp/spe-candidate
packaging/linux/test-deb.sh debian-13 /tmp/spe-candidate
```

The build uses a digest-pinned distribution image and APT’s signed indexes. Two fresh containers compile the exported source offline and must produce identical package bytes. The output records the base digest, builder image ID, source commit and tree, build package versions, signed-index hashes and artifact checksum. The Debian control file derives ELF library requirements with `dpkg-shlibdeps`. The distribution manages Python, PyYAML and Git as runtime packages. Once reviewed, the installation command for a downloaded package is `sudo apt install ./<package-file>.deb`.

## Repeat a candidate build

Retain the exact builder image privately alongside its reviewed build-inputs record. Rebuilding the builder from current APT indexes can select newer package versions. A hosted runner’s image ID alone cannot restore a deleted builder. Use a controlled builder with private storage for independent release verification.

```sh
builder=$(sed -n 's/^builder=//p' /tmp/spe-candidate/build-inputs.txt)
docker image save "$builder" -o /private/review/builder.tar
```

On the verification machine, import the retained image, supply its original immutable ID and compare manifests. The fourth argument selects a local image by ID, verifies its architecture, base and Dockerfile digest, and skips image building and dependency resolution.

```sh
docker image load -i /private/review/builder.tar
packaging/linux/build-deb.sh debian-13 "$commit" /tmp/spe-rebuild "$builder"
cmp /tmp/spe-candidate/SHA256SUMS /tmp/spe-rebuild/SHA256SUMS
```

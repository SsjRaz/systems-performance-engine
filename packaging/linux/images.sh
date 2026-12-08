# Base images for both the native builder and the clean installation check.
base_image() {
    case "$1" in
        ubuntu-24.04) echo ubuntu:24.04@sha256:168a88cc61bdd95c8f871e3903d4e0a525e340c2b28a70dadd6d1503ecc7c391 ;;
        debian-13) echo debian:13-slim@sha256:8aa5a7bf5a1955bddbe7d74fcdd0b91ab30e74362a8b73af672b0481b35b44a0 ;;
        *) echo "Supported targets are ubuntu-24.04 and debian-13" >&2; return 2 ;;
    esac
}

# Reviewing compiler-free installations

The public preview installs from source. These recipes build candidates in disposable environments. Binary distribution requires a separate decision about the specific bytes reviewed. The original flagged download from Actions run 47590672920 remains on hold.

| Candidate | Intended installation after approval | What supplies the study runtime |
| --- | --- | --- |
| Homebrew on Apple Silicon, macOS 15 or 26 | `brew install SsjRaz/spe/spe` | Homebrew dependency bottles and the formula's isolated Python environment |
| Standalone installer on Apple Silicon, deployment target macOS 15.0 | `sudo /usr/sbin/installer -pkg ./spe-arm64.pkg -target /` after obtaining the verified, signed installer | Private Python, PyYAML and Git installed with SPE |
| Ubuntu 24.04 or Debian 13, amd64 | `sudo apt install ./<reviewed-package>.deb` using the package for that distribution | APT installs the declared system libraries, Git, Python and PyYAML |

Use the [current installation instructions](../docs/DEVELOPER-PREVIEW.md) for the published source preview. Homebrew checks its own installation, prefix and support tier when selecting a bottle. Build-only dependencies such as CMake belong on the builder. A missing matching bottle can cause Homebrew to choose a source build. The standalone installer is the intended choice for someone who wants to install without Homebrew or Apple developer tools. [Homebrew installation requirements](https://docs.brew.sh/Installation#macos-requirements) · [Bottle selection](https://docs.brew.sh/Bottles)

The installed CLI needs its study interpreter and Git even for a local comparison. The application supplies the programs named in its own build, start and measurement commands. A Spring example needs its JDK, a Compose study needs Docker and Compose, and native CPU diagnosis has additional Linux profiling requirements. Replay of a recorded report can use the shipped data without starting the original application. [Supported workflows](../docs/DEVELOPER-PREVIEW.md#supported-workflows)

## Build and evidence

Run **Developer preview installation** on the exact source branch with **Build and review local distribution candidates** selected. The workflow checks out the requested commit with read-only permissions. Build products stay on the runners. Each package has its own source identity. The candidate bottle recipe starts from the reviewed public tap and its commit-pinned SPE archive. The standalone and Linux builds use the candidate source revision that configures their private or distro-managed interpreter.

Keep the run URL, source and recipe commits, dependency records, build environment, package hashes and scan results together. For a release, use a reviewed, protected ref and rebuild in an independent clean environment using the recorded toolchain and inputs. Compare the unsigned native payloads before applying timestamped signatures. Compare the Debian package bytes for the same distro and inputs. Investigate any difference before authorizing a hash. A recorded Git revision and a checksum alone cannot authenticate the publisher. [Candidate review tools](security/)

## Installation and release checks

1. Exercise the package on a fresh installation of every advertised OS/architecture. Verify the bottle receipt and the package manager's source and dependency decisions. Run the installed CLI as an ordinary user, outside the source checkout. Verify the two-revision study, measurements, report and replay, then remove the package. [Installed-package tests](tests/)
2. For macOS, record the actual patch level, architecture, developer directory and installed receipts. The hosted `macos-26` label tracks an updated image with developer tools. A separate disposable 26.0.1 guest is required for the early Tahoe/no-CLT result. Start that guest from a clean snapshot, keep Gatekeeper and browser download protection enabled, and retain download quarantine.
3. Sign the standalone payload with Developer ID Application and the installer with Developer ID Installer, using credentials confined to the release environment. Obtain an accepted notarization result, staple and validate its ticket, and assess the final package with Gatekeeper. Recompute the final checksums and repeat the package scan and install checks on the *signed, stapled bytes*. [Apple notarization guidance](https://developer.apple.com/documentation/security/notarizing-macos-software-before-distribution)
4. Have the security reviewer verify the exact final artifact, build inputs, provenance, independent rebuild and current scanner results. Check the normal download path for browser warnings. Record explicit approval for the final digest before promoting a bottle, installer or Debian package. A scan result or successful notarization cannot settle the earlier Chrome warning.

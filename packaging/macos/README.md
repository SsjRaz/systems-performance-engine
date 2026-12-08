# Standalone Apple Silicon installer

On a clean Apple Silicon build host with the Apple SDK, make, Git and CMake 3.24 or later, run the following from a committed checkout. Use an empty output directory outside the checkout.

```sh
packaging/macos/build.sh /tmp/spe-candidate
```

The script verifies three SHA-256 locked source archives, builds a private CPython 3.13 and Git for local repository operations, and installs pure-Python PyYAML directly. It builds SPE twice in separate source and build directories with deployment target 15.0 and compares the native binaries before optional Developer ID signing. Package receipts use the engine version and source commit timestamp. The checksum of the pre-signing native executable, material identities, SDK and compiler versions accompany the package. Product archives and timestamped Developer ID signatures can differ across builds.

The installer targets Apple Silicon macOS 15 and later. A reviewed installer can be installed in one command with `sudo /usr/sbin/installer -pkg ./spe-arm64.pkg -target /`. The public CLI is `/usr/local/bin/spe`. The interpreter, local Git, libraries, licenses and example live under `/usr/local/libexec/spe`. The public symlink uses no shell launcher. SPE uses absolute paths for its own Git and Python. Java, Docker, databases and compilers belong to workloads that call them. The packaged Git-study example selects the private Python for the example server as well.

An updated installer uses the same receipt, `com.github.ssjraz.spe`. To inspect installed paths use `pkgutil --files com.github.ssjraz.spe`. On removal, check that `/usr/local/bin/spe` is the link to `../libexec/spe/bin/spe`, remove that link and the private `/usr/local/libexec/spe` directory, then run `sudo pkgutil --forget com.github.ssjraz.spe`. Preserve shared parent directories.

## Developer ID and notarization

Use a controlled signing Mac with a Developer ID Application certificate, a Developer ID Installer certificate, their private keys in the keychain and access to Apple's timestamp service. Set `SPE_APPLICATION_IDENTITY`, `SPE_INSTALLER_IDENTITY` to the complete certificate names and `SPE_TEAM_ID` to the corresponding Team ID before running the builder. It checks each native code object's architecture, deployment target, loader paths, library dependencies and signature. Signed builds use the hardened runtime and secure timestamps. The builder re-expands the signed flat installer, verifies its leaf signer and checks each nested code signature, team, secure timestamp and hardened runtime.

Approve and scan the signed package bytes before submitting them to Apple. Keep all three signing identity variables set. Supply the reviewed SHA-256 and a preconfigured notarytool keychain profile to the explicit notarization step.

```sh
packaging/macos/notarize.sh /private/output/spe-arm64.pkg "$REVIEWED_SHA256" "$KEYCHAIN_PROFILE"
```

The script requires an Accepted result, retains the notary submission and JSON log, staples and verifies the ticket, repeats signature checks on the expanded final payload, assesses the result with Gatekeeper and writes a new digest beside the stapled package. Review the final stapled bytes, then test on disposable stock Apple Silicon guests with Gatekeeper enabled, including macOS 26.0.1. A current hosted macOS image only verifies its installed patch version.

## Source and licensing

`sources.lock` lists the downloaded bytes for CPython, Git and PyYAML. Git and CPython are pinned to the commits of upstream release tags. The private Git executable handles SPE's local clone, worktree and revision commands. Its exact corresponding Git source archive (including third-party notices), build script and lock ship inside the package under `share/sources`. The CPython license and upstream third-party license document accompany the Expat, HACL and libmpdec notices under `share/licenses/CPython`. PyYAML, SPE and vendored nlohmann/json notices are present under `share/licenses`. The Python parser uses PyYAML's pure-Python implementation. The built product links to Apple system libraries. Review the toolchain, locked upstream releases, dependency advisories and resulting payload before approving a binary for distribution.

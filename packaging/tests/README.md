# Testing an installed SPE candidate

Run the test kit for the same revision as the packaging recipe. Use a fresh image for each OS and package format. Keep artifacts and logs inside the review environment. The standalone smoke on a compiler-equipped macOS builder sets `SPE_TEST_SHIMS=1` to detect accidental lookup of system Git or Python. The clean-machine result requires a separate guest using its normal PATH.

## Apple Silicon guests

Use a disposable Apple Silicon Mac or macOS VM on an Apple host. For early Tahoe, restore a pristine **26.0.1** guest and record its restore image identity and build. A current runner labeled `macos-26` can be on a different patch. Repeat on the lowest macOS 15 patch intended for support. Keep Gatekeeper enabled and preserve downloaded file quarantine. Transfer the scripts as regular files. The standalone test kit consists of `clean-macos.sh`, `installed-study.sh`, and the repository's `tests/preview_install.py` in the same directory.

Log in as an ordinary admin user. Supply the absolute path to the signed, notarized candidate downloaded through the normal quarantine-preserving path, an independently reviewed SHA-256, and the expected ten-character Apple Developer Team ID from the release reviewer. The guest checks the original quarantine metadata, the installer certificate's Team ID, and the installed native executable signatures. The guest verifies the OS, architecture, clean state, developer-tools receipts, Gatekeeper assessment and installer digest, installs with the system installer, then runs the study as the logged-in user.

```sh
sh packaging/tests/clean-macos.sh 26.0.1 pkg /path/to/spe-arm64.pkg "$REVIEWED_SHA256" "$EXPECTED_TEAM_ID"
```

For a bottle test, start from a separate clean snapshot with a fresh Apple Silicon Homebrew installation in its default prefix and no developer tools. Let Homebrew bootstrap Git through its normal installer when needed. A developer-tools prompt counts as a failed test. Supply the packaging and test scripts in repository layout, together with the bottle review directory and the SHA-256 of its `bottle.sha256` from the reviewer's independent build record. The pour helper verifies that SPE and each runtime dependency were poured from bottles and runs the same study.

```sh
sh packaging/tests/clean-macos.sh 26.0.1 bottle /path/to/reviewed-bottle-directory "$REVIEWED_MANIFEST_SHA256"
```

Use the exact observed `15.x.y` for a macOS 15 test. Preserve stdout, stderr, exit status, input identities, and OS/build with the review evidence. Revert the disposable VM to its pre-install snapshot after each test. A missed image, untrusted installer, unavailable Homebrew dependency bottle or developer-tools prompt leaves that case pending. [Apple Virtualization framework](https://developer.apple.com/documentation/virtualization/running-macos-in-a-virtual-machine-on-apple-silicon)

## Linux guests

Run `packaging/linux/test-deb.sh` for each supported distribution. Its guest test installs the native Debian package through APT with normal dependency and repository verification, asserts the absence of compilers and CMake before and after installation, runs the study as `nobody`, and purges SPE.

## What a passing study covers

The validator uses the installed CLI, package data, and normal user PATH. It prepares two real commits in a temporary application repository, discovers a GET endpoint from an OpenAPI YAML document, invokes `spe doctor`, builds and starts the shipped loopback catalog, and checks every verified preflight and timed GET. It checks the report's exact Git revisions and the observed SPE source revision, verifies diagnosis status, and compares a fresh offline analysis of both the installed study and the recorded PostgreSQL example to their saved reports. The catalog uses the package-managed Python. The validator's Git path is used only to author the fixture. Neither study needs a Java toolchain, Docker or a database service.

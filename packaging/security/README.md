# Candidate review and publisher verification

Start with the exact candidate commit and identify the complete archive by SHA-256. The release recipe builds from reviewed source. Keep candidate archives in a private directory outside the checkout. GitHub-hosted jobs can run this review on their disposable builders. The checkout must be clean and contain the full Git object for the SPE source. Bottles reference the tagged engine, so fetch that commit as well.

## Scan the bytes

Install ClamAV on the review host and run FreshClam with the official database mirror. Python 3.12+, Git, and the native archive unpacker are review-host tools. Use an unprivileged account on a disposable host. Run the command from the recipe checkout. Include the builder's generated manifests, such as its image digest, dependency lists, Homebrew bottle metadata and formula.

```sh
python3 packaging/security/review.py --artifact "$PACKAGE" --ref "$SOURCE_COMMIT" \
    --evidence "$NEW_EVIDENCE_DIR" --database "$FRESHCLAM_DATABASE" \
    --material "$BUILD_RECORD"
```

The script verifies the package’s BUILD-INFO against the source commit and tree. It checks the vendored JSON dependency against committed upstream blob IDs and SHA-256 hashes. It expands Debian control and data files, the full macOS installer or the bottle. It inventories file hashes, permissions and symlinks and scans the original archive and all extracted regular files. Bottle symlink destinations are recorded without following them. Official ClamAV definitions must be at most two days old. Warnings, errors, detections and scan-size limits fail the check. The three known hashes of held GitHub artifact 15963020331, its tarball and executable are rejected.

A successful run writes `SHA256SUMS`, `clamav.log`, `payload.json` and `provenance.json`. The provenance identifies the checked-out build recipe, upstream source, build records, platform, scanner and GitHub workflow run where applicable. These records describe a candidate. The reviewer must separately establish the build's origin from a trusted checkout and workflow, verify the input packages, compare independent rebuilds, and check that the installed study tests passed on the claimed systems. The public source archives and the earlier flagged download have separate identities. The earlier Chrome verdict remains unresolved.

For Linux, compare the independent native package hashes and build dependency/version records. For macOS, compare the corresponding unsigned payload inventories and native binaries before signing. Investigate differences in builders, SDKs, dependency versions and payloads. Apple timestamps, signatures and notarization tickets change the final bytes. Scan and inventory the final signed, stapled installer again and require Gatekeeper acceptance. For a bottle, inspect Homebrew's receipt, the measured bottle checksum and the formula stanza before approval. Review Homebrew and OS runtime dependencies as well as the files distributed by SPE.

## Authenticate reviewed artifacts

After review and explicit approval, the identified release reviewer can sign the complete SHA-256 manifest with a publisher-controlled OpenPGP key. Keep this key outside pull-request jobs. Obtain its public key and full primary fingerprint through an independently authenticated channel. The following example uses the reviewer's configured GnuPG key locally.

```sh
gpg --local-user "$REVIEWER_FINGERPRINT" --armor --detach-sign \
    --output "$EVIDENCE/SHA256SUMS.asc" "$EVIDENCE/SHA256SUMS"
```

On a verifier, keep the evidence files together and provide the exact artifact and trusted public keyring.

```sh
python3 packaging/security/verify-signed.py --artifact "$PACKAGE" --evidence "$EVIDENCE" \
    --keyring "$TRUSTED_KEYRING" --fingerprint "$REVIEWER_FINGERPRINT"
```

This checks the signer’s fingerprint and the hashes of the artifact, scan log, payload inventory, provenance and all listed build records. Reviewing, scanning or signing a candidate does not upload or publish it. A Chrome or Gatekeeper block requires investigation and publisher review. See [Google's software publisher guidance](https://support.google.com/chrome/a/answer/7579095) and [Apple's notarization guidance](https://developer.apple.com/documentation/security/notarizing-macos-software-before-distribution).

## Verify the GitHub build attestation

The candidate workflow attests each tested package digest and the digest of its review manifest. The latter binds the scan log, inventory, build metadata and upstream source identity. Retrieve the expected package recipe commit and Git ref from the reviewed repository and workflow run. For bottles, the recipe commit can differ from the engine commit recorded inside the formula. Use a current GitHub CLI with artifact attestation verification.

```sh
repo=SsjRaz/systems-performance-engine
for file in "$PACKAGE" "$EVIDENCE/SHA256SUMS"
do
  gh attestation verify "$file" --repo "$repo" \
    --signer-workflow "$repo/.github/workflows/compiler-free-candidates.yml" \
    --source-ref "$REVIEWED_REF" --source-digest "$RECIPE_COMMIT" \
    --cert-oidc-issuer https://token.actions.githubusercontent.com \
    --predicate-type https://slsa.dev/provenance/v1 --deny-self-hosted-runners
done
```

Use the publisher verification above to check the detached human review signature and every entry in that authenticated manifest. An attestation identifies the workflow that produced the candidate. Publication still requires a decision on the exact reviewed bytes. Signing and stapling produce a new installer digest. On a separately authorized, protected signing workflow, attest that final digest and its new manifest after the final scan and install checks. The earlier unsigned candidate has its own attestation.

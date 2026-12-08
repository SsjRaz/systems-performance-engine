# Chrome download incident

**Disposition as of December 8, 2026: open.** The reporter saw “This file is dangerous.” when Chrome blocked `spe-macos-arm64.zip`. Keep that download and its executable on hold. Google’s detection reason and a publisher-review decision are both missing.

## What the evidence identifies

| Object | SHA-256 | Evidence |
| --- | --- | --- |
| GitHub Actions ZIP, 334,764 bytes | `21b1a9aaa8c55ae7c39cd597df668ff1b1a205b09eacb60f0b6502cd8fb38459` | Public artifact metadata and earlier offline audit |
| Inner `spe-macos-arm64.tar.gz` | `b5955bcab1c4680503039f3e11c7d1b3619f2909234cb44d6a38ada88188d848` | Earlier offline audit |
| arm64 Mach-O `spe`, 825,248 bytes | `6d60a55eaa030c416ac5224f2b58b0ff14e47580581ce309b0c96d903282c2b5` | Earlier offline audit |

Artifact **15963020331** belongs to run **47590672920** for PR #20, head `7aa4d50b370bdd9810cf1e9cbffb29da420c4963`. The prior audit records the build at the synthetic merge commit `077e40fe3760052de84d70204f66cb675a011e0e`. Both Git objects have tree `ec96ad5de65c5a8127dcbc7c9646bdb891ac3848`. GitHub still reported the artifact present at the metadata check, with expiry on January 5, 2027. The public developer preview at `f49cda0` has zero uploaded assets. [Artifact metadata](https://api.github.com/repos/SsjRaz/systems-performance-engine/actions/artifacts/15963020331) · [Run](https://github.com/SsjRaz/systems-performance-engine/actions/runs/47590672920) · [Source-only release](https://github.com/SsjRaz/systems-performance-engine/releases/tag/v0.6.0-preview.1)

The earlier audit matched packaged scripts and dependencies to source and recorded zero ClamAV detections in the ZIP, tarball and binary. It found an ad hoc Mach-O signature, no Team ID and a rejected Gatekeeper execute assessment. The earlier record lacks the interrupted download's independent digest, an independent reconstruction of the whole native executable, the original Chrome version, and a Google verdict trace. Matching CI metadata authenticates the identity of the audited ZIP up to trust in GitHub. Chrome and Gatekeeper make separate decisions.

This follow-up read GitHub metadata, source records and the previous audit. No held bytes were retrieved. Chromium exposes distinct download verdicts including dangerous, uncommon, potentially unwanted and dangerous host. The displayed warning supplies too little information to select a trigger. Google's public Safe Browsing site-status tool reports on URLs. An assessment of `github.com`, a ZIP checksum, or a successful scan of a different candidate cannot clear this particular download. No public per-file Chrome disposition was obtained. [Chromium download verdict definitions](https://github.com/chromium/chromium/blob/main/components/safe_browsing/core/common/proto/csd.proto) · [Safe Browsing site status](https://transparencyreport.google.com/safe-browsing/search)

## Publisher follow-up

1. Collect the original warning screenshot and time, precise Chrome/OS versions, Safe Browsing mode, any relevant managed Chrome policy, and the stable workflow/artifact IDs from the reporter if available. Record what was missing when the download stopped. Use the metadata link above in the case. Exclude cookies, authentication headers, private browser history and signed redirect URLs.
2. An authorized publisher should check **Search Console → Security Issues** for an affected distribution property they actually control. For a listed issue, document the alleged issue, investigation and any remediation, then request review through the report. Retain the case ID, Google's text, URLs covered and date. A repository's owner has no automatic verification rights over GitHub's download hosts. A sign-in is normally required to download an Actions artifact even when its metadata is public. [Google's publisher guidance](https://support.google.com/chrome/a/answer/7579095) · [Search Console Security Issues report](https://support.google.com/webmasters/answer/9044101) · [GitHub artifact access](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/download-workflow-artifacts)
3. If the warning concerns GitHub-hosted URLs outside the publisher's verified property, an authorized maintainer can open a GitHub Support case about the artifact and request host-owner coordination. Include the identifiers, release hold and supporting evidence. Case submission, account access and file disclosure are separate decisions for the maintainer. Neither a GitHub response about artifact integrity nor an empty Search Console report establishes a Chrome false positive. [GitHub Support](https://support.github.com/contact)

## Separate acceptance of future downloads

After the security reviewer authorizes **private staging** of specific candidate bytes, download those bytes through the proposed distribution path in current Chrome with its normal protections on a fresh Apple Silicon guest. Record the browser/OS versions, verdict, final SHA-256 and channel. A block ends that test. Retain the warning and investigate. Preserve quarantine and Gatekeeper, verify the independently authorized hash, signing Team ID and notarization, install, then exercise the full study. Validate on the earliest supported OS and the 26.0.1 no-CLT guest. The protected installer test accepts the reviewed digest and Team ID. [Clean-guest tests](../tests/README.md)

A different candidate has its own digest and approval record. Before public promotion, the reviewer must record an explicit disposition for the outstanding Chrome incident and a release decision for the exact new payload. Keep the original artifact held even if a new package passes. Changing packaging, acquiring a signature, or a later browser allowing a different file does not explain the original warning.

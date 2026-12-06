# Install the SPE developer preview

The preview compares two Git commits of a trusted application and reports how much performance changed. A diagnosed study collects additional evidence when the initial measurements establish a regression. [Read a PostgreSQL diagnostic report](reports/postgresql-order-lookup.md)

## Get a prebuilt package

Open the **Developer preview packages** workflow for the revision you intend to test. Select a successful run and download **spe-linux-x86_64** or **spe-macos-arm64** under **Artifacts**. Unzip the downloaded artifact and run the matching commands in that directory. GitHub requires a signed-in account for draft workflow artifacts, which expire after 30 days. Both packages include their source commit and tree in `BUILD-INFO`. [Package builds](https://github.com/SsjRaz/systems-performance-engine/actions/workflows/preview-packages.yml)

**Ubuntu 24.04 on x86-64**

```sh
sha256sum -c spe-linux-x86_64.deb.sha256
sudo apt install ./spe-linux-x86_64.deb
spe --version
```

APT installs the Git, Python, YAML and native library dependencies. For uninstall, run `sudo apt remove systems-performance-engine`. The example report is installed at `/usr/share/systems-performance-engine/example-report.md`.

**macOS 15 on Apple Silicon**

```sh
shasum -a 256 -c spe-macos-arm64.tar.gz.sha256
tar -xzf spe-macos-arm64.tar.gz
mkdir -p "$HOME/.local/bin"
install -m 0755 spe-macos-arm64/spe "$HOME/.local/bin/spe"
export PATH="$HOME/.local/bin:$PATH"
spe --version
```

Add the PATH line to your shell profile for future terminals. Git and Python 3.10+ on PATH are required for studies. Install PyYAML into that Python environment for YAML project discovery (a virtual environment is supported). The binary uses Apple's system libraries and an ad-hoc signature. Developer ID signing and notarization are pending. The report is in `spe-macos-arm64/docs/example-report.md`. For uninstall, remove `"$HOME/.local/bin/spe"`. Both platforms keep study results in the output directory you selected.

## Replay the measured example

Both packages include the evidence for the order lookup report. Use an empty directory and the example archive from the installed Ubuntu data directory or from `spe-macos-arm64/docs` in the extracted macOS package.

```sh
tar -xf /path/to/automated-diagnosis-linux.tar.gz
spe analyze automated-diagnosis/postgres/regression/manifest.json
```

The analyzer can reproduce the recorded regression without Java, Docker or an application checkout.

## Run your first study

Install JDK 17 or 21 with both `java` and `javac` on PATH. This example uses two real revisions of Spring’s Actuator guide. The first build downloads the guide’s Maven distribution and dependencies. Use an available loopback port 9001 for the guide’s separate management service.

```sh
git clone https://github.com/spring-guides/gs-actuator-service.git
cd gs-actuator-service
git switch --detach dc25d4ce448c0c9088b77fb04757f705b6486fe0
spe init --project complete --endpoint /hello-world --ready /hello-world \
  --expect-fields '{"/content":"Hello, Stranger!"}'
cat spe.json
spe doctor
spe study --baseline ed0da4578d4c542bbce29b3ad00193067d997d47 \
  --candidate HEAD --diagnose --output study-results
cat study-results/report.txt
```

`init` writes the reviewed application's configuration. Check the build and start commands, endpoint and expected response before running them. `doctor` checks local requirements. `study` creates isolated checkouts and serves the same verified GET from each revision. Read the paired estimate and interval in `report.txt`. An inconclusive interval is a valid outcome. To replay the primary finding, run `spe analyze study-results/manifest.json`. Diagnosis status and evidence are in `study-results/diagnosis.json`.

### Independent application trial

A locally packaged Release CLI ran the commands above on a Debian 13 x86-64 VM with JDK 21. Both upstream working trees kept their tracked source intact. Across eight pairs, all **800 timed GETs and 16 verification requests** passed. Median paired latency changed by **−3.3%**, with an exact interval of **−30.6% to +140.1%**. SPE reported an inconclusive comparison and skipped diagnosis. The native analyzer reproduced the saved report. The archive includes both commit IDs, the generated configuration, the native observations and checksums. [Download the trial evidence](../benchmarks/evidence/developer-preview-actuator.tar.gz)

## Supported workflows

| Workflow | Requirements and limits |
| --- | --- |
| Local HTTP study | A foreground process with a read-only GET, a public response check, Git and Python 3.10+. Automatic project discovery supports conventional Spring Boot Maven/Gradle layouts. Other trusted applications can use a reviewed config. |
| Docker Compose and PostgreSQL | A local Unix-socket Docker daemon, Compose v2, one app and one PostgreSQL service, disposable volumes, versioned seed and dataset verification. PostgreSQL 16 with its standard entrypoint and bundled extensions supports query-plan diagnosis. Cold image builds need registry access. |
| Native CPU diagnosis | A Linux x86-64 foreground ELF, symbols, GNU build ID, binutils, gperftools, a read-only dataset and an existing successful-request log. JVM function diagnosis is pending. |
| Command study | A foreground batch command, frozen input and verified output. Reports elapsed time, CPU time or work-unit throughput. Function-level diagnosis is unavailable for this workload. |

The tested packages target Ubuntu 24.04 x86-64 and macOS 15 arm64. Workloads, source builds and containers run with your local permissions. Use a repository, data and commands you trust. Review retained logs before sharing an application's results. [Study configurations and limits](STUDY.md)


## Promoting a reviewed build

After integration, use the successful package workflow run for the approved `main` commit. Download both platform artifacts, check their SHA-256 files and confirm the packaged `BUILD-INFO` identifies that source tree. Attach both native packages and their checksum files to a draft GitHub prerelease. Publishing that prerelease gives unauthenticated users stable downloads. This workflow only builds and tests artifacts.

# Install the SPE developer preview

The preview compares two Git commits of a trusted application and reports how much performance changed. A diagnosed study collects additional evidence when the initial measurements establish a regression. [Read a PostgreSQL diagnostic report](reports/postgresql-order-lookup.md)

## Install on Apple Silicon

Install the preview with Homebrew and Apple Command Line Tools on macOS 15 or later.

```sh
brew install --build-from-source SsjRaz/spe/spe
spe --version
brew test SsjRaz/spe/spe
```

Homebrew verifies the source archive, compiles SPE on your Mac and installs a private Python environment for project discovery. The exact source commit and tree are in `$(brew --prefix spe)/share/spe/BUILD-INFO`. To upgrade, run `brew update` followed by `brew upgrade --build-from-source SsjRaz/spe/spe`. To remove every installed SPE version, run `brew uninstall --force SsjRaz/spe/spe`. You can also remove the tap with `brew untap SsjRaz/spe`. Your study results stay in the directory you chose. [Formula and Git/CMake fallback](https://github.com/SsjRaz/homebrew-spe)

If Homebrew requests newer Command Line Tools, the published preview requires them for its source build. Compiler-free bottles, a standalone macOS installer and native Linux packages are undergoing review. [Candidate scope and installation tests](../packaging/README.md)

## Build from source on Ubuntu 24.04

```sh
sudo apt-get update
sudo apt-get install --no-install-recommends git cmake make g++-13 libcurl4-openssl-dev libssl-dev python3 python3-yaml
git clone --branch v0.6.0-preview.1 --depth 1 https://github.com/SsjRaz/systems-performance-engine.git
cd systems-performance-engine
cmake -S . -B build/release -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_COMPILER=g++-13 -DBUILD_TESTING=OFF
cmake --build build/release --target spe --parallel 2
export PATH="$PWD/build/release:$PATH"
spe --version
```

This builds inside the checkout. The PATH setting applies to the current shell.

## Replay the measured example

The Homebrew installation includes the observations from the PostgreSQL order lookup study. To reproduce its verdict in a fresh directory, run the following commands.

```sh
evidence="$(brew --prefix spe)/share/spe/automated-diagnosis-linux.tar.gz"
cd "$(mktemp -d)"
tar -xzf "$evidence"
spe analyze automated-diagnosis/postgres/regression/manifest.json
```

For a Git/CMake build, use `benchmarks/evidence/automated-diagnosis-linux.tar.gz` from the SPE checkout as the evidence file. Replay requires only SPE and the recorded files.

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

Workloads, source builds and containers run with your local permissions. Use a repository, data and commands you trust. Review retained logs before sharing an application's results. [Study configurations and limits](STUDY.md)

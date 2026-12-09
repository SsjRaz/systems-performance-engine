# Systems Performance Engine

Systems Performance Engine (SPE) is a C++20 command-line tool for investigating performance changes between two Git revisions. It can drive an HTTP service or time a batch command, verify that both revisions return the expected result, and report how much the measurements vary across fresh processes. For supported services, it can follow a regression into a PostgreSQL query plan or a native CPU profile.

**Project status.** Active development is paused. The current source preview is [v0.6.0-preview.1](https://github.com/SsjRaz/systems-performance-engine/releases/tag/v0.6.0-preview.1).

[Case studies](#measured-case-studies) · [Architecture](#how-spe-works) · [Install from source](#install-from-source) · [Replay a study](#replay-a-study)

## Measured case studies

### Why did a Meilisearch query take twice as long?

A federated search sent a 1,000-value filter to two indexes of 100,000 products each. Meilisearch v1.41.0 and v1.42.0 returned the same 20 hits in the same order. On an AMD EPYC host, latency rose from **3.26 ms to 7.37 ms**, measured as the median of eight fresh processes’ mean request latencies per release. [Workload and release measurements](benchmarks/oss/MEILI-PROFILE.md#published-releases)

![Meilisearch query latency on AMD EPYC. The release comparison measured 3.26 and 7.37 ms. In a separate v1.42.0 source-build comparison, stock measured 6.58 ms and the patch measured 3.90 ms.](docs/images/meilisearch-query-latency.png)

CPU samples pointed to the filter parser copying the same input text for individual values. A patch let those values share one copy. Across twelve pairs of stock and patched processes per configuration, mean request latency fell by a median of **42.1% on AMD** with reduced features and **28.5% on Intel Xeon** with default features. Both patched builds still trailed v1.41.0. Meilisearch independently shipped a broader fix in v1.56.1. [Two-host results](benchmarks/oss/meili-readiness/README.md#primary-timing) · [Reproduction protocol and evidence replay](benchmarks/oss/meili-readiness/REPRODUCE.md) · [Upstream fix](https://github.com/meilisearch/meilisearch/pull/6695)

### Database and batch workloads

| Study | Observation | Reproduce or inspect |
| --- | --- | --- |
| Spring Boot and PostgreSQL | A customer lookup over 240,000 identical orders rose from **2.50 ms to 13.21 ms** (median of six instance means per revision). Separate diagnostic runs showed the indexed lookup became a parallel sequential scan. The unchanged-revision control was inconclusive. | [Query plans and timing interval](docs/reports/postgresql-order-lookup.md) · [Replay below](#replay-a-study) |
| C++ batch lookup | Across six pairs on one Linux VM, median elapsed time for 60,000 lookups was **6.17 ms with binary search** and **200.81 ms with a linear scan**. Every run returned the same count and checksum. | [Fixture and reproduction commands](docs/STUDY.md#compare-a-command-workload) · [Recorded observations](benchmarks/evidence/command-lookup.tar.gz) |

### How often did SPE flag a known change?

On one Linux loopback fixture, SPE flagged an injected 3 ms delay in **8 of 8 campaigns** and raised a regression alarm in **0 of 8 unchanged campaigns**. Each campaign used eight fresh process pairs and a predeclared 10% threshold. With only eight unchanged campaigns, even zero alarms leaves a one-sided 95% upper bound of 31.2% on the false-alarm rate under the independence assumption. [Held-out controls and uncertainty bounds](benchmarks/oss/DETECTOR-RESULTS.md#held-out-controls) · [Independent k6 comparison on Spring Petclinic](docs/VALIDATION.md#executed-local-timing-observations)

## How SPE works

1. **Set up the comparison.** The Python study driver resolves the two commits, builds each distinct revision in its own Git worktree and starts fresh processes in balanced baseline/candidate order. For a service, it checks a response digest or expected JSON fields before timing. For a batch command, it freezes stdin and verifies the output digest on every invocation. [Study driver](scripts/study.py) · [Workload configuration](docs/STUDY.md)
2. **Measure work at the client.** A single C++ event loop drives concurrent HTTP/1.1 transfers through libcurl. Closed-loop runs refill slots as requests finish. Fixed-rate runs schedule arrivals independently and count missed arrivals under load. Versioned JSON records successes, failures, throughput and nearest-rank p50, p95 and p99 latency. [Event loop and measurement boundaries](docs/ARCHITECTURE.md) · [HTTP and HTTPS options](docs/USAGE.md)
3. **Decide what the evidence supports.** `spe compare` summarizes compatible saved HTTP runs. For a paired study, `spe analyze` replays the median change and its uncertainty interval from the manifest. A directional verdict requires the entire interval to clear the declared meaningful-change threshold. Separate diagnostic runs can examine PostgreSQL 16 plans or rank sampled functions in a supported Linux x86-64 executable with symbols. [Paired analysis](docs/REGRESSION.md) · [CPU attribution and revert experiment](benchmarks/cpu-profile/README.md)

## Install from source

**Apple Silicon macOS.** The Homebrew formula builds SPE locally. It requires macOS 15 or later, Homebrew and Apple Command Line Tools, and was tested on macOS 15 and 26. Homebrew supplies CMake and a private Python environment for project discovery. [Public formula](https://github.com/SsjRaz/homebrew-spe)

```sh
brew install --build-from-source SsjRaz/spe/spe
spe --version
```

**Ubuntu 24.04.** Release and ASan/UBSan tests have run on x86-64 and on arm64 in Docker. To build the tagged source and use the CLI in the current shell, run the following commands.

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

A source build needs a C++20 compiler, CMake 3.24+, a build tool and libcurl 7.85+ with asynchronous DNS. HTTPS uses a TLS-enabled libcurl. Linux also needs OpenSSL Crypto development files. Windows is unsupported. Git revision studies use Git and Python 3.10+. The application under test determines its own prerequisites. For example, the Spring guide needs JDK 17 or 21, and the Compose study needs Docker with Compose v2. [Build requirements](docs/USAGE.md) · [Supported workflows, upgrades and removal](docs/DEVELOPER-PREVIEW.md)

## Replay a study

With `spe` on your PATH, run this from the SPE checkout to reproduce the PostgreSQL verdict and its unchanged control. Both commands read the archived observations offline. On a Homebrew install, the same archive is available at `$(brew --prefix spe)/share/spe/automated-diagnosis-linux.tar.gz`.

```sh
evidence=benchmarks/evidence/automated-diagnosis-linux.tar.gz
replay_dir=$(mktemp -d)
tar -xzf "$evidence" -C "$replay_dir"
spe analyze "$replay_dir/automated-diagnosis/postgres/regression/manifest.json"
spe analyze "$replay_dir/automated-diagnosis/postgres/control/manifest.json"
```

The first report gives a **+462.5% median paired latency change** with an interval of **+379.8% to +566.9%**. The second reports an inconclusive comparison. [Recorded report](docs/reports/postgresql-order-lookup.md) · [Archive checksums and native CPU replay instructions](docs/STUDY.md#replay-the-measured-examples)

To collect fresh measurements, the local example compares a Python service before and after a 12 ms delay, then runs the same commit on both sides. The Spring walkthrough shows how to run `spe init`, review the generated build and launch commands, check prerequisites with `spe doctor` and start a study. Live studies execute trusted application code with your permissions. [Run the local example](docs/STUDY.md#try-a-controlled-regression) · [Compare two pinned Spring revisions](docs/DEVELOPER-PREVIEW.md#run-your-first-study)

## License

SPE is licensed under [Apache 2.0](LICENSE). The vendored nlohmann/json header retains its [MIT license](third_party/nlohmann/LICENSE.MIT). The Spring Petclinic patches retain the [upstream attribution](benchmarks/petclinic/NOTICE.txt) and [Petclinic license](benchmarks/petclinic/PETCLINIC-LICENSE.txt).

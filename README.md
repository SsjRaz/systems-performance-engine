# Systems Performance Engine

Systems Performance Engine (SPE) is a C++20 command-line tool for running concurrent HTTP and HTTPS workloads and comparing backend service performance.

## Install the source developer preview

On Apple Silicon with macOS 15 or later, Homebrew and Apple Command Line Tools, build SPE locally with one command.

```sh
brew install --build-from-source SsjRaz/spe/spe
```

Run `spe --version` to check the installation. To remove all installed versions, run `brew uninstall --force SsjRaz/spe/spe`. [Ubuntu source build, upgrades and diagnostic replay](docs/DEVELOPER-PREVIEW.md) · [Homebrew formula](https://github.com/SsjRaz/homebrew-spe)

### Compare two revisions

This quick start uses two commits of Spring’s Actuator guide. Have JDK 17 or 21 on PATH, allow the first Maven build to download dependencies, and leave loopback port 9001 available.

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

Review the generated commands before running a study. SPE builds and launches each trusted revision, verifies the response and reports the paired performance change. An inconclusive result means the measurements could not resolve a meaningful change. [Example PostgreSQL diagnostic report](docs/reports/postgresql-order-lookup.md)

### Supported workflows and limits

| Study | Preview support |
| --- | --- |
| Local HTTP | A foreground service with a read-only GET and a verifiable response. Automatic discovery covers conventional Spring Boot Maven and Gradle projects. |
| Docker Compose | One application and one PostgreSQL service with disposable volumes and verified seed data. Query-plan diagnosis supports PostgreSQL 16. |
| Native CPU | Function-level sampling requires a supported Linux x86-64 executable with symbols. JVM method profiling is unavailable. |
| Batch command | A foreground command with frozen input and verified output. The report covers elapsed time, CPU time or throughput. |

Live workloads execute with your permissions. Use trusted repositories and inputs. [Configuration and platform requirements](docs/DEVELOPER-PREVIEW.md#supported-workflows)

## Why one Meilisearch query took twice as long after an upgrade

On an AMD EPYC host, a federated search took **3.26 ms on Meilisearch v1.41.0** and **7.37 ms on v1.42.0**. SPE replayed `POST /multi-search` with the filter `articleNumber IN ['1', '2', …, '1000']` across two catalogs of 100,000 products each. Both releases returned the same 20 hits in the same order. [Query body](https://github.com/SsjRaz/systems-performance-engine/blob/d51983436d0dc6865a1e6b00eaea75e77f9a5dfd/benchmarks/oss/meilisearch_bench.py#L47-L54)

![Median of run means on AMD EPYC. Published releases took 3.26 ms on v1.41.0 and 7.37 ms on v1.42.0. In a separate v1.42.0 source-build comparison, stock took 6.58 ms and the shared-filter-text build took 3.90 ms.](docs/images/meilisearch-query-latency.png)

CPU profiles pointed to the v1.42.0 filter parser, which copied the full filter text for individual list values. We changed those values to share one copy. Across paired runs, mean latency fell by a median of **42.1% on AMD** with reduced features and **28.5% on Intel** with default features. The patched build still trailed v1.41.0. [Release timings and patch](https://github.com/SsjRaz/systems-performance-engine/blob/1bedb7ebd173666aeb87a2b24e799d9817e16fcc/benchmarks/oss/MEILI-PROFILE.md#published-releases) · [Two-host study](https://github.com/SsjRaz/systems-performance-engine/blob/36486826e515c4ee86cc1e1ed99b42873e46e224/benchmarks/oss/meili-readiness/README.md#primary-timing)

Meilisearch independently shipped a broader fix for long filters in v1.56.1, written by `@dureuill`. [Upstream fix](https://github.com/meilisearch/meilisearch/pull/6695) · [Release notes](https://github.com/meilisearch/meilisearch/releases/tag/v1.56.1)

## Aim

Help backend developers understand how code changes affect service performance before those changes reach production. For example, after changing a database query, run the same endpoint workload against both versions and compare throughput, tail latency, and failures. Repeating the workload against unchanged code gives those differences context.

## Current capabilities

**Early development.** The native runner supports untimed response verification, descriptive saved-result comparison and advisory paired regression analysis. Trace replay remains planned.

- Set up an existing Spring Boot project with `spe init`, then check its dependencies with `spe doctor`. [Try it on Spring’s REST guide](docs/STUDY.md#onboard-an-existing-spring-application)
- Compare a batch program with `spe study` using frozen stdin, a verified output digest and elapsed or CPU time per fresh process. [Run the C++ lookup example](docs/STUDY.md#compare-a-command-workload)
- Compare two Git commits with `spe study --baseline main --candidate HEAD`. SPE builds each revision, starts fresh instances and reports the paired change. Add `--diagnose` to inspect PostgreSQL query plans or sample a supported native Linux service after a regression. [Local-process example](docs/STUDY.md#try-a-controlled-regression) · [Spring Boot and PostgreSQL example](docs/STUDY.md#compare-a-compose-application) · [Native CPU setup](docs/STUDY.md#diagnose-cpu-in-a-native-http-service)
- Run GET and HEAD with connection reuse. POST, PUT, PATCH, and DELETE use a fresh connection for each write and default to one request. POST, PUT, and PATCH accept a private binary payload up to 64 KiB. [HTTP methods and bodies](docs/USAGE.md#http-methods-and-request-bodies)
- Set a target arrival rate and duration with `--rate` and `--duration-ms`. The runner measures dispatch delay and counts arrivals missed under overload. [Fixed-rate scheduling](docs/USAGE.md#fixed-rate-scheduling)
- Run two weighted GET paths on one origin and see throughput, latency and missed arrivals for each path. [Endpoint mixes](docs/USAGE.md#two-endpoint-workloads)
- Test authenticated endpoints with verified HTTPS, optional custom CA trust, and headers loaded from a private file. Reports omit header values and retain the target URL, including its query.
- Record throughput, mean latency, and nearest-rank p50, p95, and p99 in versioned JSON. Request counts distinguish successes, failures, cancellations, and requests that never started.
- Compare one or more compatible saved runs per version with `spe compare`. It reports percentage changes and run-to-run variation. Failed or incomplete runs produce diagnostics without performance deltas.

## Platforms

| Platform | Verification |
| --- | --- |
| macOS arm64 | Homebrew source installation tested on macOS 15 and 26. |
| Linux arm64 | Release and ASan/UBSan tests passed on Ubuntu 24.04 in Docker. |
| Linux x86-64 | GitHub Actions runs Release and ASan/UBSan tests on Ubuntu 24.04. |
| Windows | Unsupported. |

Building requires a C++20 compiler, CMake 3.24+, and libcurl 7.85+ with asynchronous DNS. HTTPS requires TLS support in libcurl. Linux also requires OpenSSL Crypto development files. Tests use Python 3.10+ and the OpenSSL CLI.

## Run and compare

From the repository root, build the CLI and start the included loopback HTTP service in one terminal.

```sh
cmake -S . -B build/release -DCMAKE_BUILD_TYPE=Release
cmake --build build/release --parallel 2
ctest --test-dir build/release --output-on-failure
python3 tests/http_server.py --port 8080
```

In a second terminal at the repository root, run two measurements against the same service. Each invocation of this example creates a fresh results directory.

```sh
results=$(mktemp -d build/example.XXXXXX)
for version in baseline candidate; do
  build/release/spe http://127.0.0.1:8080/ok \
    --requests 100 --concurrency 4 --timeout-ms 1000 \
    --json "$results/$version.json" || break
done
build/release/spe compare "$results/baseline.json" "$results/candidate.json"
```

This is an unchanged-service control. Both labels refer to the same code, so the observed difference illustrates run-to-run variation. To measure a code change, run the baseline, replace the service with the candidate at the same address, and repeat the workload. Stop the example service with Ctrl-C.

## Interpreting results

The default closed-loop workload refills each client slot on completion, so the offered load falls as responses slow down. A fixed-rate workload schedules arrivals independently. Check delivered and missed counts before interpreting its latency percentiles. Latency is measured at the client and includes connection setup when needed.

In controlled Spring Petclinic experiments, SPE and k6 both observed a slowdown when the service added a 5 ms delay. Removing a redundant owner lookup produced a much smaller difference that unchanged-code variation could explain. The historical saved results provide descriptive differences. New prespecified experiments with native preflights can use paired regression analysis. [Experiment results and controls](docs/VALIDATION.md#executed-local-timing-observations)

## Documentation

- Build options, authentication, CLI flags, and result fields — [Usage reference](docs/USAGE.md)
- Petclinic setup, k6 comparisons, and recorded findings — [Measurement validation](docs/VALIDATION.md)
- Paired regression analysis, held-out false-alarm and detection measurements — [Method](docs/REGRESSION.md) · [Results](benchmarks/oss/DETECTOR-RESULTS.md)
- Sampled application CPU per successful request, source locations, and controlled recovery — [Differential CPU study](benchmarks/cpu-profile/README.md)
- Federated search and Git repository reads on pinned application releases — [Meilisearch and Gitea benchmarks](benchmarks/oss/README.md)
- The event loop, connection handling, and measurement boundaries — [Architecture](docs/ARCHITECTURE.md)
- Work in progress and planned milestones — [Roadmap](docs/ROADMAP.md)

## License

Systems Performance Engine is licensed under the [Apache License 2.0](LICENSE). The vendored nlohmann/json header retains its [MIT license](third_party/nlohmann/LICENSE.MIT). The Spring Petclinic benchmark patches retain the [upstream attribution](benchmarks/petclinic/NOTICE.txt) and [Petclinic license](benchmarks/petclinic/PETCLINIC-LICENSE.txt).

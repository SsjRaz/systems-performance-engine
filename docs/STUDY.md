# Compare two Git revisions

Run `spe study --baseline main --candidate HEAD --config spe.json` inside a trusted local application repository. SPE resolves both commits, builds each distinct revision once and measures a read-only HTTP GET on fresh application instances. Choose a local process or a two-service Docker Compose application with PostgreSQL. The terminal report names both commits and gives the paired change, uncertainty interval and advisory verdict.

## Onboard an existing Spring application

From a shell with `spe`, Git, Python 3.10+ and JDK 17 or 21 on PATH, try the independently maintained Spring REST guide. Maven's wrapper downloads its build dependencies on first use.

```sh
git clone https://github.com/spring-guides/gs-rest-service.git
cd gs-rest-service
git switch --detach 1d175bdfdb7c552ec62a78cba29cb2905c6e42ad
spe init --project complete --expect-fields '{"/content":"Hello, World!"}'
cat spe.json
spe doctor
spe study --baseline 74d0f65df66ba898ee3ce6eaf5ce3ccfc6ce27f9 --candidate HEAD --config spe.json
```

Two decisions were needed in this repository. `complete` selects the finished application among several examples. The response rule checks the greeting text and allows the request counter to change. SPE discovered both wrappers, selected Maven, found `GET /greeting`, used it for readiness and located the packaged Boot JAR in each checkout. The generated configuration ran unchanged on two upstream commits. All 800 timed requests and 16 correctness preflights passed. The paired result was inconclusive. These commits exercise setup and comparison with the same Maven application code. The same generated file also ran against upstream’s Spring Boot 4.0.0 upgrade at `ccccdcd71c068276d2fc5ccf1e155e26a5614a7c` from the 3.5.3 baseline. All 800 timed GETs and 16 preflights in that separate experiment passed. Its latency interval crossed zero. [Replayable results and generated configuration](../benchmarks/evidence/spring-rest-onboarding.tar.gz)

`init` reads tracked project files, prints detected files and mappings, and labels proposed choices. It creates one private JSON file at `--config` (default `spe.json`) and refuses to overwrite an existing file. Review the commands, target revisions, read-only behavior of the chosen GET and expected public response before running the study. Build scripts and application code execute with your privileges during `study`.

- Select among modules with `--project` and build systems with `--build-system maven|gradle`. The local adapter understands conventional executable Boot JARs under `target/` and `build/libs/`. It binds the application to loopback and starts it with a restricted environment. Local auto-setup declines conventional external data dependencies and config imports.
- Literal Spring GET mappings, default-profile servlet paths, Actuator health conventions and simple OpenAPI operations can supply endpoint candidates. Use `--endpoint` for a concrete read-only path and `--ready` for a different readiness probe. Provide a known response digest or 1–16 public JSON pointer assertions. SPE does not send discovery requests. Authenticated operations, unresolved parameters, profile-specific routing and custom handlers need a reviewed manual choice.
- For the two-service Spring/PostgreSQL adapter, SPE inspects the resolved local Compose model, app build, database service, port and tracked seed and fingerprint SQL. Select ambiguous inputs with `--compose`, `--app`, `--database`, `--app-port`, `--seed-sql` and `--verify-sql`. Use paths relative to the Git root. Generated studies verify the Spring JDBC URL points at the disposable service and database in each revision. Review the SQL, application code and any custom connection configuration. Passwords stay out of the generated JSON. In the order-summary fixture, supplying the concrete customer path and expected fields produced a runnable configuration. All 16 measured instances recorded the same logical dataset fingerprint and all 16 projects were cleaned up.
- YAML discovery uses PyYAML in the Python installation on PATH (`python3-yaml` on Debian/Ubuntu). Compose discovery also requires Docker Compose v2. `spe doctor --config FILE` checks the current checkout, required executables, response policy and measurement bounds. For Compose it validates the model and SQL files and probes the local Unix-socket daemon. Build outputs, other revisions and live responses are verified during the study. Both onboarding commands leave project build scripts, SQL and workloads unexecuted.

## Try a controlled regression

Paste this block from the SPE repository root with CMake, the SPE build dependencies, Git and Python 3.10+ on your path. It creates a disposable application repository. The second commit adds 12 ms to the lookup and returns the same JSON. The final command runs an unchanged-commit control.

```sh
(
  set -eu
  cmake -S . -B build/release -DCMAKE_BUILD_TYPE=Release
  cmake --build build/release --target spe --parallel 2
  spe="$PWD/build/release/spe"
  demo=$(mktemp -d)
  cp -R examples/git-study/. "$demo"
  cd "$demo"
  git init -q -b main
  git config user.name "SPE demo"
  git config user.email "demo@example.invalid"
  git add service spe.json
  git commit -qm "Baseline catalog lookup"
  git switch -qc slower
  printf 'DELAY_MS = 15\n' > service/cost.py
  git commit -qam "Add 12 ms to the catalog lookup"

  "$spe" study --baseline main --candidate HEAD --config spe.json --output changed
  "$spe" study --baseline HEAD --candidate HEAD --config spe.json --output control
)
```

The default example sends 24 timed GETs per fresh process. Across eight pairs, the delayed commit should show a regression. For the unchanged control an interval crossing the 10% threshold band gives an inconclusive verdict. Host load affects both measurements. [Example configuration](../examples/git-study/spe.json) · [Paired analysis method](REGRESSION.md)

## Compare a Compose application

The example measures a Spring Boot order-summary endpoint backed by PostgreSQL 16. A customer has 240 of the 240,000 seeded orders. The baseline can look up those orders by index. The second commit changes the predicate to `customer_id + 0 = ?`, which returns the same 240 orders and makes PostgreSQL scan the table. [Application and study configuration](../examples/compose-study) · [Query](../examples/compose-study/src/main/resources/summary.sql)

Run this from the SPE repository root with Git, Python 3.10+, CMake, the native build dependencies and a local Docker daemon with Compose v2 and BuildKit. The first image build downloads Maven dependencies. The commands create a temporary Git repository with two actual commits and run both comparisons.

```sh
(
  set -eu
  cmake -S . -B build/release -DCMAKE_BUILD_TYPE=Release
  cmake --build build/release --target spe --parallel 2
  spe="$PWD/build/release/spe"
  demo=$(mktemp -d)
  cp -R examples/compose-study/. "$demo"
  cd "$demo"
  git init -qb main
  git config user.name "SPE demo"
  git config user.email "demo@example.invalid"
  git add .
  git commit -qm "Index customer order summaries"
  git switch -qc slower
  query=src/main/resources/summary.sql
  sed 's/WHERE customer_id =/WHERE customer_id + 0 =/' "$query" > "$query.tmp"
  mv "$query.tmp" "$query"
  git commit -qam "Compute the predicate on every order"

  "$spe" study --baseline main --candidate HEAD --diagnose --output changed
  "$spe" study --baseline main --candidate main --diagnose --output control
)
```

For an existing application, keep its versioned Compose file and Dockerfile. Add a `compose` object to your study configuration in place of the local `build` and `start` fields. Keep the same readiness path, read-only endpoint, native response rule and measurement settings.

```json
"compose": {
  "file": "compose.yaml", "app": "app", "app_port": 8080, "database": "db",
  "seed_sql": "db/seed.sql", "verify_sql": "db/verify.sql",
  "user": "study", "dbname": "orders"
}
```

Paths are relative to each revision's checkout. The application needs a local Dockerfile build, and the database needs an image containing `psql`, a project-local named data volume and an enabled healthcheck. Use a check that succeeds when the final server accepts connections. `user` and `dbname` default to `postgres`. Configure database access inside the Compose application so that `psql` can connect noninteractively from the database container. Pin database and base image digests and application dependency versions when replaying a study across hosts. [Example Compose file](../examples/compose-study/compose.yaml)

SPE runs the following lifecycle for each entry in the predeclared pair order.

1. Start a fresh, uniquely named project with an empty PostgreSQL volume. SPE inspects the project's database container and checks its image ID. Once Docker reports it running and healthy, SPE runs the seed SQL in one transaction inside that exact container. The seed can create the schema and insert fixtures. This version seeds before starting the application.
2. Launch the revision's application image. Publish its configured container port on the same loopback port for both arms. Wait for a native GET to the readiness path. Run the verification SQL in a read-only transaction. It must return one stable, nonempty fingerprint row covering the data that matters to the workload. Both revisions must provide identical seed and verification scripts and use the same resolved database image.
3. Run the existing untimed native response preflight and timed requests. Check the dataset fingerprint again and verify the service identities after measurement. A mismatch stops the study before paired analysis. The native output stays in a `.partial.json` file until the checks and teardown succeed. The example hashes every order in primary-key order. [Seed SQL](../examples/compose-study/db/seed.sql) · [Fingerprint SQL](../examples/compose-study/db/verify.sql)
4. Remove that project's containers, volumes and networks. SPE also releases its temporary application image tags at study exit. The Docker layer cache and downloaded registry images can be reused. Ctrl-C and SIGTERM use the same project-scoped teardown.

This backend supports two trusted services on a local Unix-socket Docker daemon. Versioned Compose environment settings, commands, local build arguments and healthchecks can vary by revision. SPE assigns project-local resource names and exposes only the application port on loopback. Shared or external volumes and networks, host bind mounts, fixed container names, extra services and remote build contexts are outside this initial scope. Compose files, Dockerfiles and SQL execute with your local Docker permissions and must be reviewed.

`environment.json` records the Docker and Compose versions, Git revisions, application and database image identities, Compose configuration and SQL hashes, observed dataset fingerprints, per-run container and volume identities, and teardown status. Use it alongside `manifest.json`, the native per-run JSON files and `report.json`. A fresh volume isolates database contents. The example's fingerprint query reads every row before timing, so the results describe a warmed dataset. Host load and application warmup can still affect latency.

To exercise the full Compose integration suite, add `-DSPE_TEST_COMPOSE=ON` when configuring the SPE build. Build the engine and run `ctest --test-dir build/release -R compose_postgres_study --output-on-failure`. A local Docker daemon is required when this test is enabled. The suite saves both study reports and the PostgreSQL execution plans under `build/release/test-results/compose/`.

## Diagnose a PostgreSQL regression

Run the Compose example above, or run this in your own trusted application checkout after reviewing `spe.json`.

```sh
spe study --baseline main --candidate HEAD --diagnose --output study-results
```

SPE reads `./spe.json` by default. Use `--config FILE` to select another file. A primary regression triggers two additional pairs in opposite orders. Each replay gets the same built images, fresh database volume, seed, dataset checks, endpoint, verification policy and request budget. The independent primary verdict remains replayable with `spe analyze study-results/manifest.json`. An improvement or inconclusive verdict skips collection.

The PostgreSQL 16 adapter requires the standard server entrypoint, bundled `pg_stat_statements` and `auto_explain`, and a study database owner with the privileges to create the extension, reset statistics and read the server's JSON log. The diagnostic settings apply only to the fresh SPE-owned projects. The adapter checks the container ID, image and Compose project before using its local database socket. No application code or sample query is required.

`report.txt` names any suspected relation group and shows observed plan nodes and database execution milliseconds per completed HTTP operation. `diagnosis.json` contains each statement's query ID, plan shapes, calls, total execution time, output rows, shared and temporary block activity, and PostgreSQL block I/O times. The denominator includes the one successful verification request and every successful timed GET in the diagnostic window. A shared block read may be served from the OS cache. SQL text, bindings, predicates and connection settings are excluded from this report. Treat schema identifiers as application metadata and review private build and service logs before sharing them.

Queries can change IDs across revisions. SPE compares the combined statement cost for the same set of schema-qualified relations in both arms and identifies a suspect only when execution time rises in both pairs. Concurrent queries and background activity can contribute. An observed scan change gives a developer a query to investigate. Confirm its causal effect with an index or query change and a fresh unprofiled study.

Capture supports up to 1,000 requests, 256 distinct statements and 2 MiB of plan log per diagnostic window. Raw server logs live on an 8 MiB memory-backed mount in the owned database container. SPE checks that PostgreSQL flushed the opening and closing markers and matches each plan count to its signed `pg_stat_statements.queryid`. Incomplete captures or evicted statistics withhold a suspect. A failed replay or teardown returns a failure and preserves the primary report. Command studies retain their command measurements. The existing native CPU collector requires compatible binary identities and application receipts. [Differential CPU profiling](../benchmarks/cpu-profile/README.md)

## Diagnose CPU in a native HTTP service

On Linux x86-64, a local foreground ELF can use the same `--diagnose` command. Install gperftools' `libprofiler.so.0` and GNU binutils. The executable must have a GNU SHA-1 build ID and symbols for the functions of interest. Compile with debug information for file and line locations. The `start` command must name the built executable directly, for example `["./target", "{port}"]`.

Add two application-specific facts to the reviewed study configuration. Identify the file backing the workload's read-only dataset and an existing application access-log suffix emitted once per successful request to the measured endpoint. The service should flush this log to stdout or stderr. A server with a separate worker process or a SIGUSR2 handler needs a different collector.

```json
"native_cpu": {
  "dataset_file": "parcels.txt",
  "receipt_suffix": "GET /quote 200"
}
```

The driver witnesses the live binary and dataset metadata in the unprofiled instances. After a confirmed regression, it hashes those files, loads gperftools into four fresh application processes, brackets the verified GET workloads and reconciles the native successes with the application's receipts. `SPE_LIBPROFILER` can point to an absolute library path for a local installation. Raw profiles and private access logs live in the temporary instance directories.

The application user CPU estimates cover the foreground process during the request window, including the preflight. Time blocked on storage or another service belongs outside that estimate. For an eligible comparison `cpu-report.json` contains the native ranking, independent sample counts, paired deltas and stacks. Reproduce it with `spe profile-diff study-results/cpu-profile.json --json -`. Its companion `cpu-timing.json` references the original primary observations and keys their arms by the recorded ELF/runtime hashes and their workload by the dataset hash. `diagnosis.json` links these identities to the original Git revisions. A missing collector, insufficient samples or a receipt mismatch withholds function attribution. Command and JVM workloads have separate measurement contracts.

### Replay the measured examples

On one Linux x86-64 VM the Spring Boot order lookup's median paired latency increased by 462.5% across six unprofiled pairs. PostgreSQL execution for the order lookup averaged 0.216 ms per completed operation on the baseline and 9.712 ms on the candidate in two separate diagnostic pairs. PostgreSQL selected `orders_by_customer` on the baseline and a sequential scan on the candidate. The unchanged control was inconclusive and skipped diagnosis.

In the native freight fixture, the leading sampled suspect was `freight::lookup_rate` at `catalog.cpp:9`. Its estimated self user CPU increased by 1.345 ms per application-confirmed request. The archive contains the source commit and tool identities, the original timing inputs, the sanitized database observations, symbolized CPU captures, replayable reports and their checksums. [Download the measured evidence](../benchmarks/evidence/automated-diagnosis-linux.tar.gz)

```sh
mkdir -p build/diagnosis-replay
tar -xzf benchmarks/evidence/automated-diagnosis-linux.tar.gz -C build/diagnosis-replay
(
  cd build/diagnosis-replay/automated-diagnosis
  sha256sum -c SHA256SUMS
  spe analyze postgres/regression/manifest.json
  spe analyze postgres/control/manifest.json
  spe profile-diff native-cpu/native/cpu-profile.json
)
```

## Configure your application

Pass one reviewed JSON file from your working copy. SPE reads it once before resolving the two revisions. Both revisions and their build systems must be trusted because build and startup programs run with your local account permissions. Commands are argument arrays passed directly to executables. Revision selection accepts local Git references and commit IDs.

| Field | Meaning |
| --- | --- |
| `schema_version`, `workload_id` | Use schema `1` and a public identifier such as `catalog-lookup-v1`. Change the identifier when your dataset, endpoint or response contract changes. |
| `build` | Ordered list of commands run in the checkout root. Use `[]` for an interpreted app with no build step. Optional `build_timeout_s` defaults to 600 per command. |
| `start` | One foreground command, also run in the checkout root. Bind the service to `127.0.0.1` and the port supplied through `{port}` in an argument or the `SPE_PORT` environment variable. Keep child workers in the foreground process group. |
| `port` | Optional fixed local port. By default the OS chooses a port and both arms use it throughout the study. |
| `readiness` | An object with a GET `path` such as `/ready` and optional `timeout_ms` (default 10000). A completed 2xx response makes the instance ready. |
| `endpoint` | The read-only GET path, including an optional query string. The path is included in saved results. |
| `expected_response` | One native verification rule, such as `{"fields":{"/answer":42}}` or `{"sha256":"<lowercase hex digest>"}`. SPE verifies an untimed GET before the timed requests for each instance. [Response policies](USAGE.md#untimed-response-verification) |
| `measurement` | Optional settings. Defaults are 8 pairs, 50 requests per process, concurrency 1, a 1000 ms request timeout, `mean_latency_ms` and a 10% meaningful change. |

Use `pairs` (6–100), `requests`, `concurrency`, `timeout_ms`, `metric` and `meaningful_change_percent` to adjust the measurement. The other supported metrics are `p95_latency_ms` and `successful_rps`. An optional unsigned 32-bit `seed` repeats the randomized, balanced arm order. The plan records the chosen order before either build starts. [Example with these field names](../examples/git-study/spe.json)

Each distinct commit gets a detached checkout in a temporary local clone. With a local-process study, each run gets a new process group and an empty directory in `SPE_INSTANCE_DIR` and `TMPDIR`. Keep the measured endpoint read-only and put transient service state there. Builds and versioned input files are shared by fresh starts of the same revision. Local-process studies require you to provision external services and identical test data.

## Compare a command workload

With `spe`, a C++ compiler, Git and Python 3.10+ on PATH, run this from the SPE repository. The fixture builder creates a new Git repository with two deterministic commits. Its only algorithm change replaces binary search over sorted keys with a linear scan.

```sh
work=$(mktemp -d)
python3 examples/command-study/prepare.py "$work/lookup"
cd "$work/lookup"
spe doctor --config spe.json
spe study --baseline main --candidate linear --config spe.json --output "$work/changed"
spe study --baseline main --candidate main --config spe.json --output "$work/control"
spe analyze "$work/changed/manifest.json"
```

For your own CLI, provide a trusted build argument array and one foreground command. Use `"./tool"` for a built executable, or an argument such as `"{checkout}/target/app.jar"` for a revision-specific artifact. `working_directory` selects the project directory within a checkout. Every timed invocation starts in a new empty directory with private `HOME` and `TMPDIR`, the C locale and UTC. SPE preserves PATH and JAVA_HOME. The child must wait for its workers. Builds and inputs outside the disposable execution directory are shared within an arm, so use read-only build products. [Complete example configuration](../examples/command-study/spe.json)

| Command setting | Contract |
| --- | --- |
| `argv` | Direct executable arguments. Choose deterministic options and seeds appropriate to your application. |
| `stdin`, `stdin_sha256` | A regular file relative to the project and the expected lowercase digest of its exact bytes. SPE verifies and snapshots it before building each revision. |
| `stdout_sha256` | SHA-256 of the entire expected binary stdout stream including any final newline. The expected exit status is zero. A mismatch stops the experiment and leaves the instance out of analysis. |
| `work_units`, `unit` | The known amount of completed work represented by verified output, for example 60,000 lookups per invocation. Supply this from your workload contract. SPE does not infer it from output size. |
| `measurement` | Choose one primary metric from `elapsed_ms`, `cpu_ms` and `work_units_per_second`. Use `timeout_ms` per process, a balanced pair count, seed and meaningful-change threshold. |

**Timing scope.** One observation is one fresh invocation. Monotonic elapsed time runs from process launch through observed foreground exit and includes startup, I/O, output transport and shutdown. CPU time comes from POSIX `wait4` user and system resource usage for the foreground command, including descendants it waits for on Linux. Throughput divides verified completed units by total elapsed seconds. A larger batch can amortize startup. This adapter does not estimate warm steady-state throughput or separate JVM startup time. No HTTP requests or HTTP metrics enter a command report.

On one Linux x86-64 VM, six pairs of the 60,000-lookup fixture produced median process times of 6.17 ms for binary search and 200.81 ms for the linear scan. Median paired elapsed change was +3,176.8%, with an exact median interval of +2,342.8% to +3,261.6%. Both produced the same count and checksum in every run. With the baseline commit on both arms the interval was −13.3% to +14.1%, giving an inconclusive verdict at the predeclared 35% threshold. These figures describe this fixture and host. The archive contains the config, manifests, verified observations and both reports. [Replayable command evidence](../benchmarks/evidence/command-lookup.tar.gz)

## Read the results

SPE prints the absolute results directory at startup. Supply a new path under an existing directory with `--output` to keep it in a particular location. The default is a unique directory under the system temporary directory.

- `manifest.json` records the resolved commit IDs, metric, threshold and run order. Each run has its own native JSON result and application log. Build logs identify the commit.
- `report.txt` and `report.json` contain the completed paired analysis. To replay it, run `spe analyze /path/to/results/manifest.json`.
- `status.json` records the stage, measurement settings and completion state. A failed build, readiness timeout or failed measurement stops the study. Partial results and logs stay available for diagnosis. SPE releases its process groups and temporary checkouts on success, failure, Ctrl-C or SIGTERM.

A completed analysis exits 0 for regression, improvement or inconclusive. A failed response preflight exits 3 and skips timed requests for that instance. Build and startup failures exit 1. Invalid configuration exits 2. Interrupt and termination signals yield 130 and 143 respectively. The verdict applies to the configured workload and host.

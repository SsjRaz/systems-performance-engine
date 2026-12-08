"""Local Git study orchestration, embedded in the spe executable by CMake."""

import argparse
from contextlib import contextmanager, ExitStack, nullcontext
from functools import partial
import json
import math
import os
from pathlib import Path
import random
import re
import secrets
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time

from study_compose import ComposeStudy, checked_path, file_digest
from study_diagnosis import InsufficientEvidence, PostgresDiagnosis, UnsupportedDiagnosis
from study_cpu import NativeCPU
import onboarding
from study_command import CommandStudy, contract


class StudyError(Exception):
    def __init__(self, message, code=1):
        super().__init__(message)
        self.code = code


def require(condition, message):
    if not condition:
        raise StudyError(message, 2)


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "duplicate key in study configuration")
        result[key] = value
    return result


def fields(obj, required, optional=()):
    require(isinstance(obj, dict), "expected a configuration object")
    for key in required:
        require(key in obj, f"missing configuration field {key}")
    require(not (obj.keys() - set(required) - set(optional)), "unknown configuration field")


def integer(obj, key, low, high):
    value = obj[key]
    require(type(value) is int and low <= value <= high, f"{key} must be an integer in {low}..{high}")


def route(path):
    require(
        isinstance(path, str)
        and path.startswith("/")
        and not path.startswith("//")
        and len(path) <= 8000
        and re.fullmatch(r"[!-~]+", path)
        and not any(c in path for c in "\\#"),
        "endpoint and readiness paths must be origin-relative ASCII paths",
    )


def load_config(path):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK), "rb") as stream:
        require(
            stat.S_ISREG(os.fstat(stream.fileno()).st_mode),
            "configuration must be a regular JSON file",
        )
        raw = stream.read(65537)
    require(len(raw) <= 65536, "configuration exceeds 64 KiB")
    try:
        cfg = json.loads(raw, object_pairs_hook=unique_keys)
    except (ValueError, RecursionError) as error:
        raise StudyError("invalid study configuration JSON", 2) from error
    return validate_config(cfg)


def validate_http(cfg):
    route(cfg["endpoint"])
    ready = cfg["readiness"]
    fields(ready, ("path",), ("timeout_ms",))
    route(ready["path"])
    ready.setdefault("timeout_ms", 10000)
    integer(ready, "timeout_ms", 1, 3600000)
    cfg.setdefault("port", 0)
    integer(cfg, "port", 0, 65535)
    rule = cfg["expected_response"]
    require(
        isinstance(rule, dict) and set(rule) in ({"fields"}, {"sha256"}),
        "expected_response requires one native fields or sha256 rule",
    )
    if "sha256" in rule:
        require(
            isinstance(rule["sha256"], str) and re.fullmatch(r"[0-9a-f]{64}", rule["sha256"]),
            "expected_response needs a lowercase SHA-256 digest",
        )
    else:
        values = rule["fields"]
        require(
            isinstance(values, dict) and 1 <= len(values) <= 16,
            "expected_response needs 1..16 JSON pointer assertions",
        )
        for pointer, value in values.items():
            require(
                len(pointer.encode()) <= 256
                and (not pointer or pointer.startswith("/"))
                and not re.search(r"~(?![01])", pointer)
                and (value is None or type(value) in (bool, int, float, str))
                and (type(value) is not float or math.isfinite(value)),
                "invalid expected_response pointer or scalar",
            )


def validate_config(cfg):
    require(isinstance(cfg, dict), "expected a study configuration object")
    compose = "compose" in cfg
    command = "command" in cfg
    backend_fields = ("compose",) if compose else ("build", "command" if command else "start")
    fields(
        cfg,
        (
            "schema_version",
            "workload_id",
            *backend_fields,
            *(() if command else ("readiness", "endpoint", "expected_response")),
        ),
        (
            "measurement",
            "build_timeout_s",
            *(() if command else ("port",)),
            *(() if compose else ("working_directory",)),
            *(("native_cpu",) if not compose and not command else ()),
        ),
    )
    integer(cfg, "schema_version", 1, 1)
    require(
        isinstance(cfg["workload_id"], str)
        and re.fullmatch(r"[A-Za-z0-9._-]{1,80}", cfg["workload_id"]),
        "workload_id must be a public identifier of 1..80 characters",
    )
    if compose:
        backend = cfg["compose"]
        fields(
            backend,
            ("file", "app", "database", "app_port", "seed_sql", "verify_sql"),
            ("user", "dbname", "verify_spring_datasource"),
        )
        require(
            type(backend.get("verify_spring_datasource", False)) is bool,
            "expected a boolean datasource guard",
        )
        integer(backend, "app_port", 1, 65535)
        backend.setdefault("user", "postgres")
        backend.setdefault("dbname", "postgres")
        for key in ("app", "database", "user", "dbname"):
            require(
                isinstance(backend[key], str)
                and re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,62}", backend[key]),
                f"invalid Compose {key}",
            )
        require(
            backend["app"] != backend["database"],
            "application and database must be separate services",
        )
        for key in ("file", "seed_sql", "verify_sql"):
            value = backend[key]
            require(
                isinstance(value, str)
                and value
                and "\0" not in value
                and not Path(value).is_absolute()
                and ".." not in Path(value).parts,
                f"{key} must be a checkout-relative path",
            )
    else:
        directory = cfg.get("working_directory", ".")
        require(
            isinstance(directory, str)
            and directory
            and "\0" not in directory
            and not Path(directory).is_absolute()
            and ".." not in Path(directory).parts,
            "working_directory must be checkout-relative",
        )
        require(isinstance(cfg["build"], list), "build must be a list of commands")
        if command:
            spec = cfg["command"]
            fields(spec, ("argv", "stdin", "stdin_sha256", "stdout_sha256", "work_units", "unit"))
            for key in ("stdin_sha256", "stdout_sha256"):
                require(
                    isinstance(spec[key], str) and re.fullmatch(r"[0-9a-f]{64}", spec[key]),
                    f"{key} must be a lowercase SHA-256 digest",
                )
            path = spec["stdin"]
            require(
                isinstance(path, str)
                and path
                and "\0" not in path
                and not Path(path).is_absolute()
                and ".." not in Path(path).parts,
                "stdin must be a project-relative file",
            )
            integer(spec, "work_units", 1, 10**12)
            require(
                isinstance(spec["unit"], str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", spec["unit"]),
                "unit must be a public identifier",
            )
        for cmd in [*cfg["build"], cfg["command"]["argv"] if command else cfg["start"]]:
            require(
                isinstance(cmd, list)
                and cmd
                and all(isinstance(arg, str) and "\0" not in arg for arg in cmd)
                and cmd[0],
                "commands must be argument arrays with an executable",
            )
    if not command:
        validate_http(cfg)
    if "native_cpu" in cfg:
        cpu = cfg["native_cpu"]
        fields(cpu, ("dataset_file", "receipt_suffix"))
        path = cpu["dataset_file"]
        require(
            isinstance(path, str)
            and path
            and "\0" not in path
            and not Path(path).is_absolute()
            and ".." not in Path(path).parts,
            "native_cpu dataset_file must be checkout-relative",
        )
        require(
            isinstance(cpu["receipt_suffix"], str)
            and re.fullmatch(r"[ -~]{1,256}", cpu["receipt_suffix"]),
            "native_cpu receipt_suffix must be a single printable access-log line suffix",
        )
    cfg.setdefault("build_timeout_s", 600)
    integer(cfg, "build_timeout_s", 1, 86400)
    measure = cfg.setdefault("measurement", {})
    defaults = dict(
        pairs=8,
        **({} if command else dict(requests=50, concurrency=1)),
        timeout_ms=1000,
        metric="elapsed_ms" if command else "mean_latency_ms",
        meaningful_change_percent=10,
        seed=secrets.randbits(32),
    )
    fields(measure, (), defaults)
    for key, value in defaults.items():
        measure.setdefault(key, value)
    for key, low, high in (
        ("pairs", 6, 100),
        *(() if command else (("requests", 1, 1000000), ("concurrency", 1, 1024))),
        ("timeout_ms", 1, 3600000),
        ("seed", 0, 2**32 - 1),
    ):
        integer(measure, key, low, high)
    require(
        measure["metric"]
        in (
            ("elapsed_ms", "cpu_ms", "work_units_per_second")
            if command
            else ("mean_latency_ms", "p95_latency_ms", "successful_rps")
        ),
        "unknown primary metric",
    )
    threshold = measure["meaningful_change_percent"]
    require(
        type(threshold) in (float, int) and 0 < threshold < 100,
        "threshold must be between 0 and 100 percent",
    )
    return cfg


stop_signal = 0


def request_stop(signum, _frame):
    # Defer unwinding until every spawned group is inside its cleanup scope.
    global stop_signal
    stop_signal = signum


def checkpoint():
    if stop_signal:
        raise StudyError(f"interrupted by {signal.Signals(stop_signal).name}", 128 + stop_signal)


@contextmanager
def process(
    argv,
    cwd,
    *,
    stdin=None,
    stdout=subprocess.DEVNULL,
    stderr=subprocess.STDOUT,
    env=None,
    cleanup=False,
):
    if not cleanup:
        checkpoint()
    child = subprocess.Popen(
        argv,
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL if stdin is None else stdin,
        stdout=stdout,
        stderr=stderr,
        start_new_session=True,
    )
    try:
        yield child
    finally:
        # The group may still have workers even if its foreground leader exited.
        try:
            os.killpg(child.pid, signal.SIGTERM)
            try:
                child.wait(timeout=1)
            except subprocess.TimeoutExpired:
                pass
            os.killpg(child.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        child.wait()
        # On Linux the launcher is a subreaper. A build can leave workers to
        # us when its leader exits. Only wait for members of this owned group.
        while True:
            try:
                os.waitpid(-child.pid, 0)
            except ChildProcessError:
                break


def alive(server):
    if server is not None and server.poll() is not None:
        raise StudyError(f"application exited with status {server.returncode}")


def run(argv, cwd, timeout, *, server=None, cleanup=False, **options):
    with process(argv, cwd, cleanup=cleanup, **options) as child:
        deadline = time.monotonic() + timeout
        while True:
            if not cleanup:
                checkpoint()
            alive(server)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("command timed out")
            try:
                code = child.wait(timeout=min(remaining, 0.1))
            except subprocess.TimeoutExpired:
                continue
            if not cleanup:
                checkpoint()
            alive(server)
            return code


def checkout_environment():
    # A parent Git hook may have exported its own index or working tree.
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def git(cwd, *args):
    env = checkout_environment()
    env.update(
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_NO_LAZY_FETCH="1",
        GIT_NO_REPLACE_OBJECTS="1",
        GIT_ALLOW_PROTOCOL="file",
        GIT_TERMINAL_PROMPT="0",
    )
    with tempfile.TemporaryFile() as output:
        code = run(
            [
                onboarding.GIT_EXECUTABLE,
                "-c",
                "core.hooksPath=" + os.devnull,
                "-c",
                "core.fsmonitor=false",
                "-c",
                "maintenance.auto=false",
                *args,
            ],
            cwd,
            600,
            env=env,
            stdout=output,
            stderr=None,
        )
        if code:
            raise StudyError(f"git {args[0]} failed (exit {code})")
        output.seek(0)
        return os.fsdecode(output.read()).rstrip("\n")


def write_json(path, doc):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(doc, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    temporary.replace(path)


def make_plan(cfg, revisions):
    settings = cfg["measurement"]
    order = [i % 2 == 0 for i in range(settings["pairs"])]
    random.Random(settings["seed"]).shuffle(order)
    blocks = []
    for i, baseline_first in enumerate(order, 1):
        name = f"pair-{i:03}"
        runs = []
        for arm in ("baseline", "candidate") if baseline_first else ("candidate", "baseline"):
            instance = f"{name}-{arm}"
            runs.append(dict(arm=arm, instance=instance, result=instance + ".json"))
        blocks.append(dict(id=name, runs=runs))
    workload = (
        dict(schema_version=2, workload_kind="command", command_contract=contract(cfg))
        if "command" in cfg
        else dict(schema_version=1, private_inputs_confirmed=False)
    )
    return dict(
        **workload,
        experiment_id="study-" + secrets.token_hex(8),
        workload_id=cfg["workload_id"],
        baseline_version=revisions["baseline"],
        candidate_version=revisions["candidate"],
        metric=settings["metric"],
        meaningful_change_percent=settings["meaningful_change_percent"],
        blocks=blocks,
    )


def local_build(cfg, checkout, stream):
    checkout = checked_path(checkout, cfg.get("working_directory", "."), directory=True)
    if "{boot_jar}" in cfg.get("start", []):
        onboarding.check_local_spring(checkout)
    for command in cfg["build"]:
        code = run(
            command,
            checkout,
            cfg["build_timeout_s"],
            stdout=stream,
            env=checkout_environment(),
        )
        if code:
            raise StudyError(f"build command exited with status {code}")


def build_revisions(repo, work, output, revisions, build, stage):
    private = work / "source.git"
    git(work, "clone", "--quiet", "--bare", "--shared", "--template=", "--", repo, private)
    checkouts = {}
    for revision in dict.fromkeys(revisions.values()):
        checkout = work / revision
        stage(f"checkout {revision}")
        git(private, "worktree", "add", "--quiet", "--detach", "--", checkout, revision)
        log = output / f"build-{revision}.log"
        with log.open("xb") as stream:
            stage(f"build {revision[:12]} ({log.name})")
            build(checkout, stream)
        checkouts[revision] = checkout
    return checkouts


def available_port(port):
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", port))
        sock.listen(1)
        return sock.getsockname()[1]


def wait_ready(engine, server, origin, ready, work):
    deadline = time.monotonic() + ready["timeout_ms"] / 1000
    last = "no completed probe"
    while True:
        checkpoint()
        alive(server)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise StudyError(f"readiness timed out ({last})")
        timeout_ms = max(1, int(1000 * remaining))
        with tempfile.TemporaryFile() as receipt:
            code = run(
                [
                    engine, origin + ready["path"], "--requests", "1", "--concurrency", "1",
                    "--timeout-ms", str(timeout_ms), "--json", "-",
                ],
                work, 2 + timeout_ms / 1000, server=server, stdout=receipt, stderr=subprocess.DEVNULL,
            )
            if code in (0, 3):
                receipt.seek(0)
                result = json.load(receipt)
                last = f"HTTP {result['http_status_counts']}, transport {result['transport_error_counts']}"
        if code == 0 and time.monotonic() <= deadline:
            return
        if code not in (0, 3):
            raise StudyError(f"native readiness request failed (exit {code})")
        time.sleep(min(0.05, max(0, deadline - time.monotonic())))


@contextmanager
def local_instance(cfg, work, checkout, port, name, log, ready, *, monitor=None, observer=None):
    origin = f"http://127.0.0.1:{port}"
    root = checkout
    checkout = checked_path(checkout, cfg.get("working_directory", "."), directory=True)
    command = [arg.replace("{port}", str(port)) for arg in cfg["start"]]
    with tempfile.TemporaryDirectory(dir=work) as instance:
        env = dict(
            checkout_environment(),
            SPE_PORT=str(port),
            SPE_INSTANCE_DIR=instance,
            TMPDIR=instance,
        )
        if "{boot_jar}" in command:
            command[command.index("{boot_jar}")] = str(onboarding.boot_jar(checkout))
            # Spring and Java accept configuration from inherited environment variables.
            env = {
                key: env[key]
                for key in (
                    "PATH",
                    "LANG",
                    "LC_ALL",
                    "TZ",
                    "JAVA_HOME",
                    "SPE_PORT",
                    "SPE_INSTANCE_DIR",
                    "TMPDIR",
                )
                if key in env
            }
            env["HOME"] = instance
        available_port(port)
        app_log = Path(instance) / "app.log"
        if observer:
            sampler = observer.sampler(Path(instance))
            env.update(sampler.environment())
        with (
            app_log.open("xb") if observer else nullcontext(log) as destination,
            process(command, checkout, env=env, stdout=destination) as server,
        ):
            ready(server, origin)
            if monitor and not observer:
                monitor.witness(root, checkout, server.pid)
            with observer.window(sampler, root, server, app_log, name) if observer else nullcontext():
                yield server, origin
            if monitor and not observer:
                monitor.witness(root, checkout, server.pid)
        # A foreground command must release its listener when its group stops.
        available_port(port)


def measure(engine, checkout, work, output, row, cfg, port, policy, stage, instance, window_limit=None):
    name = row["instance"]
    settings = cfg["measurement"]
    result = output / row["result"]
    # The native engine finishes before Compose validates the live database and
    # container identities. Only publish an analyzer input after that scope exits.
    native_output = result.with_suffix(".partial.json") if "compose" in cfg else result
    stage(f"{name} startup ({name}.log)")
    with (
        (output / (name + ".log")).open("xb") as log,
        instance(
            checkout, port, name, log, partial(wait_ready, engine, ready=cfg["readiness"], work=work)
        ) as (server, origin),
    ):
        stage(f"{name} measurement ({name}.log)")
        argv = [engine, origin + cfg["endpoint"], "--verify-response", policy, "--json", native_output]
        for key in ("requests", "concurrency", "timeout_ms"):
            argv.extend(["--" + key.replace("_", "-"), str(settings[key])])
        budget = 5 + (settings["requests"] + 1) * settings["timeout_ms"] / 1000
        if window_limit:
            budget = min(budget, window_limit)
        code = run(argv, work, budget, stdout=log, server=server)
        if code == 3:
            failure = json.loads(native_output.read_text())["verification"]["failure"]
            raise StudyError(failure or "incomplete native measurement", 3)
        if code:
            raise StudyError(f"native measurement exited with status {code}", 2 if code == 2 else 1)
    if native_output != result:
        native_output.replace(result)


def http_backend(engine, cfg, work, output, status, stage, resources, diagnosing):
    policy = work / "policy.json"
    policy.touch(mode=0o600, exist_ok=False)
    with policy.open("w", encoding="utf-8") as stream:
        json.dump(
            dict(policy_id=cfg["workload_id"], endpoints=[cfg["expected_response"]]),
            stream,
            allow_nan=False,
        )
    stage("select local application port")
    port = available_port(cfg["port"])
    status["port"] = port
    adapter = None
    if "compose" in cfg:
        backend = resources.enter_context(ComposeStudy(cfg, work, output, run, write_json))
        build = partial(backend.prepare, port=port)
        instance = backend.instance
        adapter = PostgresDiagnosis(backend)
    else:
        build = partial(local_build, cfg)
        if diagnosing and "native_cpu" in cfg:
            adapter = NativeCPU(engine, cfg, output, run, write_json)
        instance = partial(local_instance, cfg, work, monitor=adapter)

    def sample(checkout, row, destination, progress, *, observer=None):
        launch = partial(instance, observer=observer) if observer else instance
        measure(
            engine,
            checkout,
            work,
            destination,
            row,
            cfg,
            port,
            policy,
            progress,
            launch,
            getattr(observer, "max_window_s", None),
        )

    return build, sample, adapter


def analyze(engine, output, revisions, description, workload):
    with (output / "report.txt").open("x+") as summary:
        print(
            f"Baseline  {revisions['baseline']}\nCandidate {revisions['candidate']}\n"
            f"{description} ({workload})",
            file=summary,
            flush=True,
        )
        code = run(
            [engine, "analyze", "manifest.json", "--json", "report.json"], output, 120, stdout=summary
        )
        summary.seek(0)
        print(summary.read(), end="")
    if code:
        raise StudyError("native analysis could not issue a decision (see report.json)", code)


def diagnose(cfg, output, checkouts, revisions, adapter, sample, stage):
    primary = json.loads((output / "report.json").read_bytes())
    doc = dict(
        kind="spe_study_diagnosis",
        schema_version=1,
        primary_verdict=primary["verdict"],
        primary_manifest_sha256=primary["manifest_sha256"],
        revisions=revisions,
        workload_id=cfg["workload_id"],
        adapter=adapter.name if adapter else None,
    )
    try:
        if primary["verdict"] != "regression":
            doc["status"] = "skipped"
            message = f"The primary verdict was {primary['verdict']}. No diagnostic runs were started."
        elif revisions["baseline"] == revisions["candidate"]:
            doc["status"] = "skipped"
            message = "Both arms used the same Git commit and build. The timing difference cannot identify a revision-level regression."
        else:
            if adapter is None:
                reason = (
                    "Command workloads lack a compatible function-level capture contract."
                    if "command" in cfg
                    else "For native Linux CPU diagnosis, configure native_cpu with a dataset_file and an existing access-log receipt_suffix. JVM sampling is unavailable."
                )
                raise UnsupportedDiagnosis(reason)
            adapter.validate(cfg)
            destination = output / "diagnostics"
            destination.mkdir(mode=0o700)
            captures = []
            for pair, arms in enumerate((("baseline", "candidate"), ("candidate", "baseline")), 1):
                for arm in arms:
                    name = f"diagnostic-{pair:02}-{arm}"
                    row = dict(instance=name, result=name + ".json")
                    sample(checkouts[revisions[arm]], row, destination, stage, observer=adapter)
                    path = destination / row["result"]
                    native = json.loads(path.read_bytes())
                    verify, counts = native["verification"], native["counts"]
                    if (
                        verify["status"] != "passed"
                        or verify["passed"] != 1
                        or counts["successes"] != cfg["measurement"]["requests"]
                    ):
                        raise InsufficientEvidence(
                            "diagnostic replay lacked complete and verified native results"
                        )
                    captures.append(
                        dict(
                            pair=pair,
                            arm=arm,
                            instance=name,
                            native_result=str(path.relative_to(output)),
                            native_sha256=file_digest(path),
                            timed_successes=counts["successes"],
                            verified_preflights=1,
                            completed_operations=counts["successes"] + 1,
                        )
                    )
            details, message = adapter.report(captures)
            doc.update(details)
    except (UnsupportedDiagnosis, InsufficientEvidence) as error:
        doc["status"] = "unsupported" if isinstance(error, UnsupportedDiagnosis) else "inconclusive"
        message = str(error)
    except (StudyError, OSError, ValueError) as error:
        # Preserve the independent verdict while propagating workload, cleanup and signal failures.
        doc.update(status="interrupted" if stop_signal else "failed", reason=str(error))
        write_json(output / "diagnosis.json", doc)
        raise
    doc["summary"] = message
    write_json(output / "diagnosis.json", doc)
    text = f"\nDiagnosis ({doc['status']})\n{message}\n"
    with (output / "report.txt").open("a") as summary:
        summary.write(text)
    print(text, end="")


def study(args, engine, cfg, output):
    status = dict(state="running", stage="resolve local revisions", measurement=cfg["measurement"])

    def stage(label):
        checkpoint()
        status["stage"] = label
        write_json(output / "status.json", status)
        print(label, flush=True)

    try:
        stage(status["stage"])
        repo = Path(git(None, "rev-parse", "--show-toplevel"))
        revisions = {
            arm: git(repo, "rev-parse", "--verify", "--end-of-options", rev + "^{commit}")
            for arm, rev in (("baseline", args.baseline), ("candidate", args.candidate))
        }
        plan = make_plan(cfg, revisions)
        write_json(output / "manifest.json", plan)
        with (
            tempfile.TemporaryDirectory(prefix="spe-study-work-") as directory,
            ExitStack() as resources,
        ):
            work = Path(directory).resolve()
            adapter = None
            if "command" in cfg:
                commands = CommandStudy(
                    cfg, work, plan, partial(local_build, cfg), process, checkpoint, write_json
                )
                build, sample = commands.prepare, commands.measure
                description = "Fresh command including process startup"
            else:
                build, sample, adapter = http_backend(
                    engine, cfg, work, output, status, stage, resources, args.diagnose
                )
                description = "GET " + cfg["endpoint"]
            stage("prepare isolated checkouts")
            checkouts = build_revisions(repo, work, output, revisions, build, stage)
            for block in plan["blocks"]:
                for row in block["runs"]:
                    checkout = checkouts[revisions[row["arm"]]]
                    sample(checkout, row, output, stage)
            if args.diagnose:
                stage("paired analysis")
                analyze(engine, output, revisions, description, cfg["workload_id"])
                stage("diagnostic eligibility")
                diagnose(cfg, output, checkouts, revisions, adapter, sample, stage)
        if not args.diagnose:
            stage("paired analysis")
            analyze(engine, output, revisions, description, cfg["workload_id"])
        checkpoint()
        status.update(state="complete")
    except (StudyError, OSError, ValueError) as error:
        status.update(state="interrupted" if stop_signal else "failed", error=str(error))
        print(f"{status['stage']}: {error}", file=sys.stderr)
        return 128 + stop_signal if stop_signal else getattr(error, "code", 1)
    finally:
        write_json(output / "status.json", status)
    return 0


def main():
    action = sys.argv.pop(2)
    if action in ("init", "doctor"):
        try:
            return onboarding.cli(action, sys.argv[2:], git, validate_config, load_config)
        except (StudyError, ValueError, OSError, RuntimeError) as error:
            print(f"spe {action}: {error}", file=sys.stderr)
            return 2
    parser = argparse.ArgumentParser(
        prog="spe study",
        description="Compare two trusted local Git revisions with paired HTTP or command workloads.",
    )
    parser.add_argument("--baseline", required=True, metavar="REV")
    parser.add_argument("--candidate", required=True, metavar="REV")
    parser.add_argument(
        "--config",
        type=Path,
        default=Path("spe.json"),
        help="trusted configuration (default: ./spe.json)",
    )
    parser.add_argument(
        "--diagnose", action="store_true", help="investigate a confirmed regression in separate runs"
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="new results directory (default: unique directory in system temp)",
    )
    args = parser.parse_args(sys.argv[2:])
    try:
        require(sys.version_info >= (3, 10), "spe study requires Python 3.10 or newer")
        engine = shutil.which(sys.argv[1])
        require(engine is not None, "could not locate the calling spe executable")
        cfg = load_config(args.config)
        if args.output:
            output = args.output.resolve()
            output.mkdir(mode=0o700)
        else:
            output = Path(tempfile.mkdtemp(prefix="spe-study-results-")).resolve()
        print(f"Study results: {output}", flush=True)
        return study(args, Path(engine).resolve(), cfg, output)
    except (OSError, StudyError) as error:
        print(f"spe study: {error}", file=sys.stderr)
        return getattr(error, "code", 1)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    sys.exit(main())

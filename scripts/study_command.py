"""Measure a fresh, foreground POSIX command against a frozen byte stream."""

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import selectors
import signal
import socket
import subprocess
import tempfile
import time

from study_compose import checked_path


class CommandMismatch(ValueError):
    code = 3


def contract(cfg):
    cmd = cfg["command"]
    invocation = json.dumps([cfg.get("working_directory", "."), cmd["argv"]], separators=(",", ":"))
    return dict(
        timing_scope="fresh_process_startup_inclusive",
        argv_sha256=hashlib.sha256(invocation.encode()).hexdigest(),
        stdin_sha256=cmd["stdin_sha256"],
        stdout_sha256=cmd["stdout_sha256"],
        exit_code=0,
        unit=cmd["unit"],
        work_units=cmd["work_units"],
        timeout_ms=cfg["measurement"]["timeout_ms"],
    )


def verify_input(project, cmd, destination=None, checkpoint=None):
    digest = hashlib.sha256()
    with checked_path(project, cmd["stdin"]).open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            if checkpoint is not None:
                checkpoint()
            digest.update(chunk)
            if destination is not None:
                destination.write(chunk)
    if digest.hexdigest() != cmd["stdin_sha256"]:
        raise CommandMismatch("stdin SHA-256 mismatch")


@contextmanager
def child_events():
    # A SIGCHLD wakeup gives short processes and commands that close stdout early
    # the same timing boundary. A polling backoff would bias fast commands.
    reader, writer = socket.socketpair()
    with reader, writer:
        reader.setblocking(False)
        writer.setblocking(False)
        previous_handler = signal.signal(signal.SIGCHLD, lambda *_: None)
        previous_fd = signal.set_wakeup_fd(writer.fileno(), warn_on_full_buffer=False)
        try:
            yield reader
        finally:
            signal.set_wakeup_fd(previous_fd)
            signal.signal(signal.SIGCHLD, previous_handler)


def observe(child, signals, start, timeout_ms, checkpoint):
    digest = hashlib.sha256()
    deadline = start + timeout_ms * 1_000_000
    finished = usage = None
    with selectors.DefaultSelector() as events, child.stdout as stdout:
        events.register(signals, selectors.EVENT_READ)
        events.register(stdout, selectors.EVENT_READ)
        while True:
            checkpoint()
            if finished is None:
                pid, status, usage = os.wait4(child.pid, os.WNOHANG)
                if pid:
                    finished = time.monotonic_ns()
                    child.returncode = os.waitstatus_to_exitcode(status)
                    if child.returncode:
                        raise CommandMismatch(f"command exited with status {child.returncode}")
                    try:
                        os.killpg(child.pid, 0)
                    except ProcessLookupError:
                        pass
                    else:
                        raise CommandMismatch("foreground command left a running process group")
            if finished is not None and stdout.closed:
                break
            remaining = (deadline - time.monotonic_ns()) / 1e9
            if remaining <= 0:
                raise TimeoutError("command timed out")
            for key, _ in events.select(remaining):
                if key.fileobj is signals:
                    signals.recv(4096)
                else:
                    chunk = os.read(stdout.fileno(), 65536)
                    if chunk:
                        digest.update(chunk)
                    else:
                        events.unregister(stdout)
                        stdout.close()
    if finished > deadline:
        raise TimeoutError("command timed out")
    return dict(
        started_monotonic_ns=start,
        elapsed_ns=finished - start,
        user_cpu_us=round(usage.ru_utime * 1e6),
        system_cpu_us=round(usage.ru_stime * 1e6),
        stdout_sha256=digest.hexdigest(),
        exit_code=child.returncode,
    )


class CommandStudy:
    def __init__(self, cfg, work, plan, build, process, checkpoint, write_json):
        self.cfg, self.work, self.plan = cfg, work, plan
        self.build, self.process, self.checkpoint, self.write_json = (
            build,
            process,
            checkpoint,
            write_json,
        )

    def prepare(self, checkout, log):
        project = checked_path(checkout, self.cfg.get("working_directory", "."), directory=True)
        # Snapshot the exact Git input before invoking any build command.
        with (self.work / (checkout.name + ".stdin")).open("xb") as frozen:
            verify_input(project, self.cfg["command"], frozen, self.checkpoint)
        self.build(checkout, log)

    def measure(self, checkout, row, output, stage):
        project = checked_path(checkout, self.cfg.get("working_directory", "."), directory=True)
        argv = [arg.replace("{checkout}", str(project)) for arg in self.cfg["command"]["argv"]]
        if "/" in argv[0] and not Path(argv[0]).is_absolute():
            argv[0] = str(checked_path(project, argv[0]))
        spec = self.plan["command_contract"]
        stage(row["instance"] + " command measurement")
        with (
            tempfile.TemporaryDirectory(dir=self.work) as instance,
            (self.work / (checkout.name + ".stdin")).open("rb") as input_stream,
            child_events() as signals,
        ):
            env = {
                key: os.environ[key] for key in ("PATH", "JAVA_HOME") if key in os.environ
            }
            env.update(HOME=instance, TMPDIR=instance, SPE_INSTANCE_DIR=instance, LC_ALL="C", TZ="UTC")
            start = time.monotonic_ns()
            with self.process(
                argv,
                instance,
                stdin=input_stream,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env=env,
            ) as child:
                result = observe(child, signals, start, spec["timeout_ms"], self.checkpoint)
        if result["stdout_sha256"] != spec["stdout_sha256"]:
            raise CommandMismatch("stdout SHA-256 mismatch")
        result.update(
            kind="spe_command_result",
            schema_version=1,
            experiment_id=self.plan["experiment_id"],
            workload_id=self.plan["workload_id"],
            revision=checkout.name,
            instance=row["instance"],
            contract=spec,
            completed_units=spec["work_units"],
        )
        self.write_json(output / row["result"], result)

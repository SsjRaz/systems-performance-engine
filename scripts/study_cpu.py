"""Source-free gperftools collection for a local foreground ELF with existing access logs."""

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import signal
import subprocess
import sys
import time

from study_compose import checked_path, file_digest
from study_diagnosis import InsufficientEvidence, UnsupportedDiagnosis
from study_samples import HZ, Sampler, compact, elf_stacks, raw_profile


def stamp(path):
    st = path.stat()
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def snapshot(pid):
    stat = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    status = Path(f"/proc/{pid}/status").read_text()
    return (
        time.monotonic_ns(),
        int(stat[11]),
        int(stat[12]),
        int(re.search(r"VmHWM:\s+(\d+) kB", status)[1]),
        len(os.sched_getaffinity(pid)),
    )


def has_workers(pid):
    for path in Path(f"/proc/{pid}/task").glob("*/children"):
        try:
            if path.read_bytes().strip():
                return True
        except FileNotFoundError:
            continue  # A short-lived thread exited during enumeration.
    return False


def profiler_library():
    if override := os.environ.get("SPE_LIBPROFILER"):
        path = Path(override)
        if path.is_absolute() and path.is_file():
            return path.resolve()
    elif ldconfig := shutil.which("ldconfig"):
        cache = subprocess.run([ldconfig, "-p"], capture_output=True, text=True, timeout=5)
        for line in cache.stdout.splitlines():
            if "libprofiler.so.0 " in line and "x86-64" in line:
                path = Path(line.rpartition(" => ")[2])
                if path.is_absolute() and path.is_file():
                    return path.resolve()
    raise UnsupportedDiagnosis(
        "install the x86-64 gperftools libprofiler runtime or set SPE_LIBPROFILER to its absolute path"
    )


class NativeCPU:
    name = "linux-native-cpu"
    max_window_s = 120

    def __init__(self, engine, cfg, output, run, write_json):
        self.engine, self.cfg, self.output = engine, cfg, output
        self.run, self.write = run, write_json
        self.identities = {}
        self.targets = {}
        self.captured = {}
        self.unavailable = ""
        self.runtime = hashlib.sha256(
            json.dumps(
                {
                    key: cfg.get(key)
                    for key in ("start", "working_directory", "endpoint", "expected_response")
                },
                sort_keys=True,
            ).encode()
        ).hexdigest()

    def identify(self, root, binary, dataset, pid):
        live = Path(f"/proc/{pid}/exe")
        if not live.samefile(binary):
            raise ValueError("start must directly launch the checkout's native executable")
        identity = (binary, stamp(live), dataset, stamp(dataset))
        if self.identities.setdefault(root, identity) != identity:
            raise ValueError("the executable or dataset changed across study instances")

    def witness(self, root, cwd, pid):
        # Only file metadata is read at the edges of the unprofiled instances. Defer
        # hashing and all profiler discovery until after the independent timing verdict.
        if self.unavailable:
            return
        try:
            executable = self.cfg["start"][0]
            if "/" not in executable or Path(executable).is_absolute():
                raise ValueError("start must directly name a checkout-relative native executable")
            binary = checked_path(root, cwd / executable)
            dataset = checked_path(root, self.cfg["native_cpu"]["dataset_file"])
            self.identify(root, binary, dataset, pid)
            if has_workers(pid):
                raise ValueError("native CPU diagnosis covers one foreground process and its threads")
            status = Path(f"/proc/{pid}/status").read_text()
            caught = int(re.search(r"^SigCgt:\s*(\w+)", status, re.M)[1], 16)
            if caught & (1 << (signal.SIGUSR2 - 1)):
                raise ValueError("the unprofiled application already handles SIGUSR2")
        except (ValueError, OSError) as error:
            self.unavailable = (
                str(error)
                if isinstance(error, ValueError)
                else "could not verify the live executable and dataset on this host"
            )

    def validate(self, cfg):
        if sys.platform != "linux" or platform.machine() != "x86_64" or not hasattr(os, "pidfd_open"):
            raise UnsupportedDiagnosis("native CPU sampling requires Linux x86-64 with pidfd support")
        if self.unavailable:
            raise UnsupportedDiagnosis(self.unavailable)
        if any(
            os.environ.get(k)
            for k in (
                "LD_PRELOAD",
                "LD_AUDIT",
                "CPUPROFILE",
                "CPUPROFILE_REALTIME",
                "CPUPROFILE_PER_THREAD_TIMERS",
            )
        ):
            raise UnsupportedDiagnosis(
                "the primary environment contains application instrumentation overrides"
            )
        if not all(shutil.which(tool) for tool in ("readelf", "addr2line")):
            raise UnsupportedDiagnosis("native CPU sampling requires GNU readelf and addr2line")
        self.library = profiler_library()
        hz = os.sysconf("SC_CLK_TCK")
        if 1000000 % hz:
            raise UnsupportedDiagnosis(
                "native profiler requires an integral process-clock tick in microseconds"
            )
        self.tick = 1000000 // hz
        datasets = set()
        for root, (binary, primary, dataset, data_stamp) in self.identities.items():
            if stamp(binary) != primary or stamp(dataset) != data_stamp:
                raise InsufficientEvidence("build or dataset changed since primary timing")
            with binary.open("rb") as f:
                if f.read(6) != b"\x7fELF\x02\x01":
                    raise UnsupportedDiagnosis("native CPU sampling requires a 64-bit little-endian ELF")
            notes = subprocess.run(["readelf", "-n", binary], capture_output=True, timeout=15, text=True)
            ident = re.search(r"Build ID: ([a-f0-9]{40})\b", notes.stdout)
            if not ident:
                raise UnsupportedDiagnosis("build the application with a GNU SHA-1 ELF build ID")
            data_hash = file_digest(dataset)
            datasets.add(data_hash)
            self.targets[root.name] = dict(
                binary_sha256=file_digest(binary),
                build_id=ident[1],
                runtime_id=self.runtime,
                dataset_sha256=data_hash,
            )
        if len(datasets) != 1:
            raise InsufficientEvidence(
                "the declared native workload dataset differs between timing arms"
            )
        self.dataset = datasets.pop()

    def sampler(self, directory):
        return Sampler(self.library, directory / "application.prof")

    @contextmanager
    def window(self, sampler, root, server, app_log, name):
        binary, _, dataset, _ = self.identities[root]
        self.identify(root, binary, dataset, server.pid)
        if has_workers(server.pid):
            raise UnsupportedDiagnosis("a worker process falls outside the native sampling window")
        if not any(
            row.endswith(" " + str(self.library))
            for row in Path(f"/proc/{server.pid}/maps").read_text().splitlines()
        ):
            raise UnsupportedDiagnosis("the foreground application did not load the gperftools runtime")
        try:
            fd = os.pidfd_open(server.pid)
        except OSError as error:
            raise UnsupportedDiagnosis(
                "the kernel denied a process handle for the owned application"
            ) from error
        try:
            offset = app_log.stat().st_size
            with sampler.active(
                server.pid, app_log, send_signal=lambda: signal.pidfd_send_signal(fd, signal.SIGUSR2)
            ):
                before = snapshot(server.pid)
                yield
                after = snapshot(server.pid)
        finally:
            os.close(fd)
        self.identify(root, binary, dataset, server.pid)
        if has_workers(server.pid):
            raise InsufficientEvidence("a worker process appeared during the native sampling window")
        size = app_log.stat().st_size - offset
        if not 0 <= size <= 8 * 1024 * 1024:
            raise InsufficientEvidence("application receipt log changed or exceeded 8 MiB")
        suffix = self.cfg["native_cpu"]["receipt_suffix"].encode()
        with app_log.open("rb") as stream:
            stream.seek(offset)
            receipts = sum(
                line.rstrip(b"\r\n").endswith(suffix)
                for line in stream.read(size).splitlines(keepends=True)
            )
        if receipts != self.cfg["measurement"]["requests"] + 1:
            raise InsufficientEvidence(
                "application access-log receipts did not match the verified preflight and timed GETs"
            )
        if not sampler.interrupts:
            raise InsufficientEvidence("no application CPU samples were delivered")
        if before[4] != after[4] or after[4] != getattr(self, "capacity", after[4]):
            raise InsufficientEvidence(
                "application CPU affinity capacity changed across diagnostic windows"
            )
        self.capacity = after[4]
        raw, maps = raw_profile(sampler.raw, sampler.interrupts)
        try:
            frames, stacks = compact(elf_stacks(raw, maps, binary), binary, root)
        except subprocess.SubprocessError as error:
            raise InsufficientEvidence("binutils could not symbolize the sampled executable") from error
        self.captured[name] = dict(
            schema_version=2,
            instance=name,
            **self.targets[root.name],
            policy_id=self.cfg["workload_id"],
            collector="gperftools",
            frequency_hz=HZ,
            samples=sampler.interrupts,
            frames=frames,
            stacks=stacks,
            resource=dict(
                collector="gperftools",
                successes=receipts - 1,
                receipts=receipts,
                preflights=1,
                user_us=(after[1] - before[1]) * self.tick,
                system_us=(after[2] - before[2]) * self.tick,
                wall_us=(after[0] - before[0]) // 1000,
                peak_rss_kib=after[3],
                cpu_capacity=self.capacity,
                clock_tick_us=self.tick,
            ),
        )

    def report(self, captures):
        timing = json.loads((self.output / "manifest.json").read_bytes())
        # profile-diff's v2 identity scheme addresses the ELF/runtime and dataset by
        # content. The companion manifest references the original, unmodified primary observations.
        for arm in ("baseline", "candidate"):
            rev = timing[arm + "_version"]
            timing[arm + "_version"] = hashlib.sha256(
                (self.targets[rev]["binary_sha256"] + "/" + self.runtime).encode()
            ).hexdigest()
        timing["workload_id"] = self.dataset
        self.write(self.output / "cpu-timing.json", timing)
        pairs = []
        for c in captures:
            record = self.captured[c["instance"]]
            native = Path(c["native_result"])
            if record["resource"]["successes"] != c["timed_successes"]:
                raise InsufficientEvidence(
                    "native successes differed from independent application receipts"
                )
            record.update(native_result=native.name, native_sha256=c["native_sha256"])
            path = native.with_suffix(".capture.json")
            self.write(self.output / path, record)
            if len(pairs) < c["pair"]:
                pairs.append(dict(id=f"cpu-{c['pair']}", runs=[]))
            pairs[-1]["runs"].append(dict(arm=c["arm"], capture=str(path)))
        plan = dict(
            schema_version=2,
            timing_manifest="cpu-timing.json",
            dataset_sha256=self.dataset,
            collector="gperftools",
            frequency_hz=HZ,
            cpu_floor_us=150,
            cpu_floor_percent=10,
            pairs=pairs,
            cpu_capacity=self.capacity,
            clock_tick_us=self.tick,
        )
        self.write(self.output / "cpu-profile.json", plan)
        with (self.output / "diagnostics" / "profile-diff.log").open("xb") as log:
            code = self.run(
                [self.engine, "profile-diff", "cpu-profile.json", "--json", "cpu-report.json"],
                self.output,
                120,
                stdout=log,
            )
        result = json.loads((self.output / "cpu-report.json").read_bytes())
        if code not in (0, 3):
            raise ValueError("native profile-diff rejected the capture: " + result["reason"])
        doc = dict(
            status="observed" if result["suspects"] else "inconclusive",
            reason=result["reason"],
            targets=self.targets,
            dataset_sha256=self.dataset,
            windows=captures,
            profile_manifest="cpu-profile.json",
            profile_report="cpu-report.json",
        )
        if not result["suspects"]:
            return doc, "CPU profile-diff withheld a function suspect (" + result["reason"] + ")."
        first = result["suspects"][0]
        location = f" ({first['source']}:{first['line']})" if first.get("source") else ""
        return doc, (
            f"Leading sampled CPU suspect is {first['symbol']}{location}.\n"
            f"Estimated self user CPU increased by {first['delta_self_us_per_success']:.1f} µs per "
            "application-confirmed request. See cpu-report.json for paired deltas and the sampled stack."
        )

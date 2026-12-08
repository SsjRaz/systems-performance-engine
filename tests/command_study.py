"""Exercise verified process measurements and offline analysis through the public CLI."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest


EXAMPLE = Path(__file__).resolve().parents[1] / "examples/command-study"


class CommandWorkload(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo = self.root / "repo"
        self.base, self.slow = subprocess.check_output(
            [sys.executable, EXAMPLE / "prepare.py", self.repo], text=True
        ).split()
        self.cfg = json.loads((self.repo / "spe.json").read_text())
        self.config = self.root / "config.json"
        self.scratch = self.root / "scratch"
        self.scratch.mkdir()
        self.env = dict(os.environ, TMPDIR=str(self.scratch))

    def args(self, out, candidate):
        self.config.write_text(json.dumps(self.cfg))
        return [
            engine,
            "study",
            "--baseline",
            self.base,
            "--candidate",
            candidate,
            "--config",
            self.config,
            "--output",
            self.root / out,
            *(["--diagnose"] if out == "changed" else []),
        ]

    def study(self, out, candidate=None, expected=0):
        p = subprocess.run(
            self.args(out, candidate or self.base),
            cwd=self.repo,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=45,
        )
        self.assertEqual(p.returncode, expected, p.stdout + p.stderr)
        self.assertEqual(list(self.scratch.iterdir()), [])
        return self.root / out

    def analyze(self, out, good=True):
        p = subprocess.run(
            [engine, "analyze", out / "manifest.json", "--json", "-"], capture_output=True, text=True
        )
        self.assertEqual(p.returncode, 0 if good else 2, p.stdout + p.stderr)
        return json.loads(p.stdout)

    def test_algorithm_and_control(self):
        changed = self.study("changed", self.slow)
        diagnosis = json.loads((changed / "diagnosis.json").read_bytes())
        self.assertEqual(diagnosis["status"], "unsupported")
        self.assertFalse((changed / "diagnostics").exists())
        report = json.loads((changed / "report.json").read_text())
        self.assertEqual(self.analyze(changed), report)
        self.assertEqual(report["verdict"], "regression")
        self.assertEqual(report["independent_pairs"], 6)
        for side in ("baseline", "candidate"):
            metrics = report["pairs"][0]["command_metrics"][side]
            self.assertGreater(metrics["cpu_ms"], 0)
            self.assertAlmostEqual(
                metrics["work_units_per_second"], 60000 / (metrics["elapsed_ms"] / 1000)
            )
        for primary in ("cpu_ms", "work_units_per_second"):
            manifest = json.loads((changed / "manifest.json").read_text())
            manifest["metric"] = primary
            (changed / "manifest.json").write_text(json.dumps(manifest))
            self.assertEqual(self.analyze(changed)["verdict"], "regression")
        control = self.study("control")
        control_report = self.analyze(control)
        self.assertEqual(control_report["baseline_version"], control_report["candidate_version"])
        self.assertEqual(len(list(control.glob("build-*.log"))), 1)
        self.assertEqual(
            control_report["command_contract"]["timing_scope"], "fresh_process_startup_inclusive"
        )
        self.assertNotIn("latency", json.dumps(control_report))
        path = control / "pair-001-baseline.json"
        sample = json.loads(path.read_text())
        for key, bad in (
            ("stdout_sha256", "0" * 64),
            ("instance", "different"),
            ("completed_units", 1),
            ("elapsed_ns", 0),
            ("exit_code", 1),
        ):
            path.write_text(json.dumps(dict(sample, **{key: bad})))
            self.analyze(control, False)

    def test_input_output_and_exit(self):
        self.cfg["build"] = []
        self.cfg["command"].update(argv=["cat"], stdout_sha256=self.cfg["command"]["stdin_sha256"])
        self.study("cat")
        self.cfg["command"]["stdout_sha256"] = "0" * 64
        out = self.study("mismatch", expected=3)
        self.assertIn("stdout SHA-256", (out / "status.json").read_text())
        self.assertEqual(list(out.glob("pair-*.json")), [])
        self.cfg["command"]["argv"] = [sys.executable, "-c", "raise SystemExit(7)"]
        out = self.study("error-exit", expected=3)
        self.assertIn("status 7", (out / "status.json").read_text())
        self.cfg["command"]["stdin_sha256"] = "f" * 64
        out = self.study("input-drift", expected=3)
        self.assertIn("stdin SHA-256", (out / "status.json").read_text())
        self.assertFalse((out / "report.json").exists())

    def test_binary_output_and_fresh_cwd(self):
        payload = bytes(range(256)) * 1024
        self.cfg["build"] = [
            [sys.executable, "-c", "open('queries.txt','w').write('changed during build')"]
        ]
        self.cfg["command"].update(
            argv=[
                sys.executable,
                "-c",
                "import os,sys; assert not os.listdir('.'); open('new','x').close(); "
                "assert sys.stdin.buffer.read()==b'20000 60000\\n'; sys.stdout.buffer.write(bytes(range(256))*1024)",
            ],
            stdout_sha256=hashlib.sha256(payload).hexdigest(),
        )
        self.study("binary")

    def blocking(self):
        marker = self.root / "pids"
        self.cfg["build"] = []
        self.cfg["command"]["argv"] = [
            sys.executable,
            "-c",
            "import os,sys,time,subprocess,pathlib; child=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']); "
            "pathlib.Path(sys.argv[1]).write_text(f'{os.getpid()} {child.pid}'); os.close(1); time.sleep(60)",
            str(marker),
        ]
        return marker

    def assert_reaped(self, marker):
        for pid in map(int, marker.read_text().split()):
            with self.assertRaises(ProcessLookupError):
                os.kill(pid, 0)

    def test_timeout(self):
        marker = self.blocking()
        self.cfg["measurement"]["timeout_ms"] = 600
        out = self.study("timeout", expected=1)
        self.assertIn("timed out", (out / "status.json").read_text())
        if sys.platform == "linux":
            self.assert_reaped(marker)

    def test_interrupt(self):
        marker = self.blocking()
        with subprocess.Popen(
            self.args("interrupted", self.base),
            cwd=self.repo,
            env=self.env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        ) as child:
            try:
                deadline = time.monotonic() + 8
                while not marker.exists() and child.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertTrue(marker.exists())
                child.send_signal(signal.SIGINT)
                output, _ = child.communicate(timeout=8)
                self.assertEqual(child.returncode, 130, output)
            finally:
                if child.poll() is None:
                    child.terminate()
        if sys.platform == "linux":
            self.assert_reaped(marker)
        self.assertEqual(list(self.scratch.iterdir()), [])
        self.assertFalse((self.root / "interrupted/report.json").exists())

    def test_invalid_settings(self):
        for k, v in (("requests", 50), ("metric", "p95_latency_ms")):
            cfg = dict(self.cfg, measurement=dict(self.cfg["measurement"], **{k: v}))
            self.config.write_text(json.dumps(cfg))
            p = subprocess.run(
                [engine, "doctor", "--config", self.config], cwd=self.repo, capture_output=True
            )
            self.assertEqual(p.returncode, 2)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--engine", required=True, type=Path)
    engine = parser.parse_args().engine.resolve()
    unittest.main(argv=[__file__], verbosity=2)

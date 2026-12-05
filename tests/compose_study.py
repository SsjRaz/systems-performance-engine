"""Run the public study CLI against real Spring Boot and PostgreSQL containers."""

import argparse
import json
import os
from pathlib import Path
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest


EXAMPLE = Path(__file__).resolve().parents[1] / "examples/compose-study"
QUERY = Path("src/main/resources/summary.sql")


class ComposeIntegration(unittest.TestCase):
    @classmethod
    def git(cls, *args):
        return subprocess.check_output(["git", *args], cwd=cls.repo, text=True, env=cls.git_env).strip()

    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(prefix="spe-compose-tests-")
        cls.addClassCleanup(temp.cleanup)
        cls.repo = Path(temp.name) / "orders service"
        shutil.copytree(EXAMPLE, cls.repo)
        cls.git_env = dict(
            os.environ, GIT_AUTHOR_DATE="2025-11-26T12:00:00Z", GIT_COMMITTER_DATE="2025-11-26T12:00:00Z"
        )
        cls.git("init", "-qb", "main")
        cls.git("config", "user.name", "SPE Compose fixture")
        cls.git("config", "user.email", "fixture@example.invalid")
        cls.git("add", ".")
        cls.git("commit", "-qm", "Index customer order summaries")
        cls.base = cls.git("rev-parse", "HEAD")
        cls.git("switch", "-qc", "slower")
        sql = cls.repo / QUERY
        fast = sql.read_text()
        slow = fast.replace("customer_id = ?", "customer_id + 0 = ?")
        assert fast != slow
        sql.write_text(slow)
        cls.git("commit", "-qam", "Compute the predicate on every order")
        cls.slow = cls.git("rev-parse", "HEAD")
        cls.artifacts.mkdir(parents=True, exist_ok=True)
        cls.evidence = Path(tempfile.mkdtemp(prefix="run-", dir=cls.artifacts))
        print(f"Compose integration evidence in {cls.evidence}", flush=True)
        # A separate user's project with the same service and volume keys stays live.
        cls.sentinel = [
            "docker",
            "compose",
            "-p",
            "spe-sentinel-" + secrets.token_hex(10),
            "-f",
            str(cls.repo / "compose.yaml"),
        ]
        cls.addClassCleanup(subprocess.run, [*cls.sentinel, "down", "-v", "--timeout", "2"], check=True)
        subprocess.run([*cls.sentinel, "up", "-d", "--wait", "--wait-timeout", "90", "db"], check=True)
        cls.sentinel_id = subprocess.check_output([*cls.sentinel, "ps", "-q", "db"], text=True).strip()
        psql = [
            *cls.sentinel,
            "exec",
            "-T",
            "db",
            "psql",
            "-XqAtw",
            "-v",
            "ON_ERROR_STOP=1",
            "-U",
            "study",
            "-d",
            "orders",
        ]
        subprocess.run(psql, input=(cls.repo / "db/seed.sql").read_bytes(), check=True)
        plans = {}
        for name, query in (("baseline", fast), ("candidate", slow)):
            plans[name] = json.loads(
                subprocess.check_output(
                    [*psql, "-c", "EXPLAIN (ANALYZE, FORMAT JSON) " + query.replace("?", "42")]
                )
            )
        (cls.evidence / "query-plans.json").write_text(json.dumps(plans, indent=2) + "\n")
        if "orders_by_customer" not in json.dumps(plans["baseline"]) or '"Seq Scan"' not in json.dumps(
            plans["candidate"]
        ):
            raise AssertionError("PostgreSQL did not produce the expected indexed and sequential plans")
        cls.psql = psql

    def setUp(self):
        self.config = json.loads((self.repo / "spe.json").read_text())
        self.out = self.evidence / self._testMethodName

    def command(self, base, candidate):
        cfg = self.out.with_suffix(".config.json")
        cfg.write_text(json.dumps(self.config))
        return [
            self.engine,
            "study",
            "--baseline",
            base,
            "--candidate",
            candidate,
            "--config",
            cfg,
            "--output",
            self.out,
            *(["--diagnose"] if self._testMethodName in ("test_regression", "test_control") else []),
        ]

    def read(self, name):
        return json.loads((self.out / name).read_text())

    def fail_with_diagnostics(self, message):
        # The fixture is public. Include its bounded stage log in CTest when an
        # expectation fails, even on runners whose workspaces disappear at exit.
        status = self.out / "status.json"
        if status.is_file():
            record = self.read("status.json")
            stage = record["stage"]
            name = stage.rpartition(" (")[2].removesuffix(")")
            filename = Path(name).name
            folder = self.out / "diagnostics" if filename.startswith("diagnostic-") else self.out
            path = folder / filename
            tail = ""
            if path.suffix == ".log" and path.is_file():
                with path.open("rb") as stream:
                    stream.seek(max(0, path.stat().st_size - 8192))
                    tail = stream.read().decode(errors="replace")
                    message += f"\nLast output from {path.name}\n" + tail
            if os.environ.get("GITHUB_ACTIONS") == "true":
                # Surface the public fixture's failing step through the Checks API too.
                excerpt = f"{self._testMethodName}: {stage}\n{record.get('error', '')}\n{tail[-3000:]}"
                escaped = excerpt.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
                print(f"\n::error title=Compose integration::{escaped}", flush=True)
        self.fail(message)

    def invoke(self, baseline, candidate, expected=0, *, error=""):
        result = subprocess.run(
            self.command(baseline, candidate), cwd=self.repo, capture_output=True, text=True, timeout=600
        )
        if result.returncode != expected or error not in result.stderr:
            self.fail_with_diagnostics(
                f"Expected exit {expected} and {error!r}, got {result.returncode}\n"
                + result.stdout
                + result.stderr
            )

    def tearDown(self):
        self.assertEqual(
            subprocess.check_output([*self.sentinel, "ps", "-q", "db"], text=True).strip(),
            self.sentinel_id,
        )
        self.assertEqual(
            subprocess.check_output(
                [*self.psql, "-c", "SELECT count(*) FROM orders"], text=True
            ).strip(),
            "240000",
        )
        if not (self.out / "environment.json").exists():
            return
        ledger = self.read("environment.json")
        remaining_volumes = set(
            subprocess.check_output(["docker", "volume", "ls", "-q"], text=True).splitlines()
        )
        for row in ledger["instances"]:
            self.assertTrue(row["cleaned"], row)
            for container in row.get("containers", {}).values():
                self.assertTrue(remaining_volumes.isdisjoint(container["volumes"]))
            for kind in (["ps", "-a"], ["network", "ls"], ["volume", "ls"]):
                self.assertFalse(
                    subprocess.check_output(
                        [
                            "docker",
                            *kind,
                            "-q",
                            "--filter",
                            "label=com.docker.compose.project=" + row["project"],
                        ]
                    ).strip()
                )
        for revision in ledger["revisions"].values():
            self.assertTrue(revision["tag_cleaned"])
            self.assertFalse(
                subprocess.check_output(["docker", "image", "ls", "-q", revision["app_tag"]]).strip()
            )

    def check_completed(self, baseline, candidate, verdict):
        self.invoke(baseline, candidate)
        report = self.read("report.json")
        self.assertEqual(
            (report["baseline_version"], report["candidate_version"], report["verdict"]),
            (baseline, candidate, verdict),
            report,
        )
        self.assertEqual(self.read("status.json")["state"], "complete")
        self.assertEqual(
            report,
            json.loads(
                subprocess.check_output(
                    [self.engine, "analyze", self.out / "manifest.json", "--json", "-"]
                )
            ),
        )
        ledger = self.read("environment.json")
        self.assertEqual(ledger["revisions"].keys(), {baseline, candidate})
        self.assertEqual(len(list(self.out.glob("build-*.log"))), len({baseline, candidate}))
        instances = [i for i in ledger["instances"] if i.get("phase") != "diagnostic"]
        self.assertEqual(len(instances), 12)
        self.assertEqual({i["dataset_sha256"] for i in instances}, {ledger["dataset_sha256"]})
        for service in ("db", "app"):
            self.assertEqual(len({i["containers"][service]["id"] for i in instances}), 12)
        self.assertEqual(len({i["project"] for i in instances}), 12)
        self.assertEqual(len({i["containers"]["db"]["volumes"][0] for i in instances}), 12)
        for row in instances:
            self.assertTrue(row["seeded"])
            self.assertEqual(
                row["database_readiness"],
                {"id": row["containers"]["db"]["id"], "state": "running", "health": "healthy"},
            )
            result = self.read(row["instance"] + ".json")
            self.assertEqual(result["verification"]["status"], "passed")
            self.assertEqual(result["counts"]["successes"], self.config["measurement"]["requests"])

    def test_regression(self):
        self.check_completed(self.base, self.slow, "regression")
        self.assertEqual(
            subprocess.check_output(
                [
                    *self.psql,
                    "-c",
                    "SELECT count(*) FROM pg_extension WHERE extname = 'pg_stat_statements'",
                ],
                text=True,
            ).strip(),
            "0",
        )
        doc = self.read("diagnosis.json")
        self.assertEqual((doc["status"], doc["suspect"]), ("observed", ["public.orders"]), doc)
        self.assertEqual(doc["primary_manifest_sha256"], self.read("report.json")["manifest_sha256"])
        ledger = self.read("environment.json")
        self.assertEqual(len({r["project"] for r in ledger["instances"]}), 16)
        self.assertEqual(len({r["containers"]["db"]["id"] for r in ledger["instances"]}), 16)
        self.assertEqual(len({r["containers"]["db"]["volumes"][0] for r in ledger["instances"]}), 16)
        self.assertEqual({r["dataset_sha256"] for r in ledger["instances"]}, {ledger["dataset_sha256"]})
        self.assertEqual(
            [w["arm"] for w in doc["windows"]], ["baseline", "candidate", "candidate", "baseline"]
        )
        for window in doc["windows"]:
            native = self.read(window["native_result"])
            self.assertEqual(native["verification"]["status"], "passed")
            self.assertEqual(window["completed_operations"], self.config["measurement"]["requests"] + 1)
            shapes = json.dumps(window["statements"])
            self.assertIn("orders_by_customer" if window["arm"] == "baseline" else "Seq Scan", shapes)
            for stmt in window["statements"]:
                self.assertTrue(-(1 << 63) <= int(stmt["query_id"]) < (1 << 63))
                self.assertEqual(sum(p["calls"] for p in stmt["plans"]), stmt["calls"])
                self.assertEqual(
                    stmt["per_operation"]["calls"], stmt["calls"] / window["completed_operations"]
                )
        row = next(r for r in doc["comparisons"] if r["relations"] == ["public.orders"])
        self.assertTrue(all(delta > 0 for delta in row["paired_exec_ms_deltas"]))
        for metrics in row["per_operation"].values():
            self.assertEqual((metrics["calls"], metrics["rows"]), (1, 1))
            self.assertGreater(metrics["shared_blks_hit"] + metrics["shared_blks_read"], 0)
        raw = json.dumps(doc)
        for private in (
            "customer_id",
            "amount_cents",
            "Filter",
            "Index Cond",
            "Query Text",
            "fixture-only",
        ):
            self.assertNotIn(private, raw)

    def test_control(self):
        self.check_completed(self.base, self.base, "inconclusive")
        self.assertEqual(self.read("diagnosis.json")["status"], "skipped")
        self.assertFalse((self.out / "diagnostics").exists())
        self.assertEqual(len(self.read("environment.json")["instances"]), 12)

    def test_content_mismatch(self):
        self.config["expected_response"] = {"fields": {"/orders": -1}}
        self.invoke(self.base, self.base, 3, error="content_mismatch")
        native = json.loads(next(self.out.glob("pair-*.json")).read_text())
        self.assertEqual(native["counts"]["started"], 0)
        self.assertFalse((self.out / "report.json").exists())

    def variant(self, path, content):
        self.git("switch", "--detach", "-q", self.base)
        (self.repo / path).write_text(content)
        self.git("commit", "-qam", self._testMethodName)
        revision = self.git("rev-parse", "HEAD")
        self.git("switch", "-q", "slower")
        return revision

    def test_unequal_seed(self):
        bad = self.variant("db/seed.sql", "SELECT 1;\n")
        self.invoke(self.base, bad, 1, error="different seed")
        self.assertEqual(self.read("environment.json")["instances"], [])

    def test_failed_seed(self):
        bad = self.variant("db/seed.sql", "SELECT * FROM missing_seed_table;\n")
        self.invoke(bad, bad, 1, error="PostgreSQL seed exited")
        self.assertIn("missing_seed_table", (self.out / "pair-001-baseline.log").read_text())
        self.assertFalse((self.out / "report.json").exists())

    def test_failed_build(self):
        bad = self.variant("Dockerfile", "FROM scratch\nCOPY missing-orders.jar /app.jar\n")
        self.invoke(bad, bad, 1, error="docker compose build app exited")
        self.assertRegex(
            (self.out / f"build-{bad}.log").read_text(),
            r"(?i)missing-orders\.jar.*(?:not found|no such file)|(?:not found|no such file).*missing-orders\.jar",
        )
        self.assertEqual(self.read("status.json")["state"], "failed")
        self.assertEqual(self.read("environment.json")["instances"], [])
        self.assertFalse((self.out / "report.json").exists())

    def test_dataset_drift(self):
        # The endpoint still returns the expected summary for customer 42, but
        # accidentally updates an unrelated order. The full dataset hash changes.
        query = self.git("show", f"{self.base}:{QUERY.as_posix()}")
        bad = self.variant(
            QUERY,
            "WITH touched AS (UPDATE orders SET amount_cents = amount_cents + 1 "
            "WHERE id = 1 RETURNING id)\n" + query + "\n",
        )
        self.invoke(bad, bad, 1, error="contents changed during measurement")
        self.assertFalse((self.out / "pair-001-baseline.json").exists())
        partial = self.read("pair-001-baseline.partial.json")
        self.assertEqual(partial["counts"]["successes"], self.config["measurement"]["requests"])
        self.assertFalse((self.out / "report.json").exists())

    def test_database_readiness(self):
        original = (self.repo / "compose.yaml").read_text()
        bad = self.variant("compose.yaml", original.replace('"pg_isready"', '"false"'))
        self.config["readiness"]["timeout_ms"] = 3000
        # This SELECT also fails if the driver tries to seed an unready, empty database.
        self.config["compose"]["seed_sql"] = "db/verify.sql"
        self.invoke(bad, bad, 1, error="PostgreSQL readiness timed out")
        (row,) = self.read("environment.json")["instances"]
        self.assertEqual(row["database_readiness"]["health"], "starting")
        self.assertFalse(row["seeded"])
        self.assertNotIn(row["project"] + "-app-1", (self.out / "pair-001-baseline.log").read_text())
        self.assertFalse(list(self.out.glob("pair-*.json")))

    def test_revision_application_readiness(self):
        original = (self.repo / "compose.yaml").read_text()
        bad = self.variant(
            "compose.yaml",
            original.replace(
                "      SPRING_DATASOURCE_URL:", "      SERVER_PORT: '8081'\n      SPRING_DATASOURCE_URL:"
            ),
        )
        self.config["readiness"]["timeout_ms"] = 12000
        self.invoke(self.base, bad, 1, error="readiness timed out")
        self.assertTrue((self.out / "pair-001-baseline.json").exists())
        self.assertFalse((self.out / "pair-001-candidate.json").exists())
        ledger = self.read("environment.json")
        self.assertNotEqual(
            ledger["revisions"][self.base]["resolved_model_sha256"],
            ledger["revisions"][bad]["resolved_model_sha256"],
        )

    def interrupt(self, signal_number, reached):
        process = subprocess.Popen(
            self.command(self.base, self.base),
            cwd=self.repo,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        try:
            deadline = time.monotonic() + 150
            while time.monotonic() < deadline and process.poll() is None:
                if reached():
                    break
                time.sleep(0.1)
            else:
                output = process.communicate()[0] if process.poll() is not None else ""
                self.fail_with_diagnostics("study failed to reach the interruption point\n" + output)
            process.send_signal(signal_number)
            log, _ = process.communicate(timeout=90)
            self.assertEqual(process.returncode, 128 + signal_number, log)
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=90)
        self.assertEqual(self.read("status.json")["state"], "interrupted")
        self.assertFalse((self.out / "report.json").exists())

    def test_interrupt_measurement(self):
        self.config["measurement"]["requests"] = 1000000
        self.interrupt(
            signal.SIGTERM,
            lambda: (self.out / "status.json").exists()
            and " measurement " in self.read("status.json")["stage"],
        )

    def test_interrupt_startup(self):
        def db_created():
            if not (self.out / "environment.json").exists():
                return False
            rows = self.read("environment.json")["instances"]
            return (
                rows
                and subprocess.check_output(
                    [
                        "docker",
                        "ps",
                        "-aq",
                        "--filter",
                        "label=com.docker.compose.project=" + rows[0]["project"],
                    ]
                ).strip()
            )

        self.interrupt(signal.SIGINT, db_created)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--engine", type=Path, required=True)
    parser.add_argument("--artifacts", type=Path, required=True)
    args, extra = parser.parse_known_args()
    ComposeIntegration.engine = args.engine.resolve()
    ComposeIntegration.artifacts = args.artifacts.resolve()
    unittest.main(argv=[sys.argv[0], *extra], verbosity=2)

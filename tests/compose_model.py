"""Exercise the owned-resource boundary before any Docker operation can mutate state."""

import copy
import json
import os
from pathlib import Path
import sys
import subprocess
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from study import diagnose, load_config, StudyError
from study_compose import checked_path, disposable_model
from study_diagnosis import plan_shape, relations


class ComposeModel(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.checkout = self.root / "checkout"
        self.checkout.mkdir()
        (self.checkout / "Dockerfile").touch()
        self.model = {
            "name": "model",
            "services": {
                "app": {
                    "build": {"context": str(self.checkout)},
                    "image": "developer:latest",
                    "ports": [{"published": "80", "target": 8080}],
                },
                "db": {
                    "image": "postgres:16",
                    "healthcheck": {"test": ["CMD", "pg_isready"]},
                    "restart": "always",
                    "volumes": [{"type": "volume", "source": "data", "target": "/data"}],
                },
            },
            "volumes": {"data": {"name": "model_data"}},
            "networks": {"default": {"name": "model_default", "ipam": {}}},
        }
        self.settings = {"app": "app", "database": "db"}

    def check_model(self, model):
        return disposable_model(model, "model", self.checkout, self.settings)

    def test_project_local_names_and_ports(self):
        model = self.check_model(self.model)
        self.assertNotIn("name", model)
        self.assertEqual(model["volumes"]["data"], {})
        self.assertNotIn("name", model["networks"]["default"])
        self.assertNotIn("ports", model["services"]["app"])
        self.assertEqual(model["services"]["db"]["restart"], "no")

    def test_public_fixture_retries_only_confirmed_dependency_failures(self):
        tool = self.root / "mvn"
        tool.write_text(
            '#!/bin/sh\necho "$*" >> calls\nif [ -e attempted ]; then exit "$SECOND"; fi\n'
            'touch attempted\necho "$FIRST"\nexit 11\n'
        )
        tool.chmod(0o755)
        pause = self.root / "sleep"
        pause.write_text("#!/bin/sh\nexit 0\n")
        pause.chmod(0o755)
        helper = Path(__file__).resolve().parents[1] / "examples/compose-study/build-jar.sh"
        central = "central (https://repo.maven.apache.org/maven2)"
        parent = "org.springframework.boot:spring-boot-starter-parent:pom:3.5.8"
        for i, (message, second, expected, calls) in enumerate(
            (
                (f"[ERROR] Could not find artifact {parent} in {central}", 0, 0, 2),
                (
                    f"[ERROR] Could not transfer artifact other from/to {central}: status code: 429, reason phrase: Too Many Requests",
                    9,
                    9,
                    2,
                ),
                (f"[ERROR] Could not find artifact example:missing:pom:1 in {central}", 0, 11, 1),
                (
                    f"[WARNING] Could not find artifact {parent} in {central}\n[ERROR] COMPILATION ERROR",
                    0,
                    11,
                    1,
                ),
            )
        ):
            work = self.root / str(i)
            work.mkdir()
            env = dict(
                os.environ,
                PATH=str(self.root) + os.pathsep + os.environ["PATH"],
                FIRST=message,
                SECOND=str(second),
                SPE_CI_CENTRAL_MIRROR="0",
            )
            result = subprocess.run(["sh", helper], cwd=work, env=env, capture_output=True)
            self.assertEqual(result.returncode, expected, result.stderr)
            self.assertEqual(
                (work / "calls").read_text().splitlines(), ["-U -B -ntp -DskipTests package"] * calls
            )

        # The CI mirror is allowed exactly once, only for a recognized transfer error.
        for status, download_attempts in (("503", 2), ("401", 1)):
            work = self.root / ("mirror-" + status)
            work.mkdir()
            env.update(
                SPE_CI_CENTRAL_MIRROR="1", SECOND="13",
                FIRST=f"[ERROR] Could not transfer artifact test from/to {central}: status code: {status}, failed",
            )
            result = subprocess.run(["sh", helper], cwd=work, env=env, capture_output=True)
            commands = (work / "calls").read_text().splitlines()
            self.assertEqual(len(commands), download_attempts)
            self.assertEqual(result.returncode, 13 if download_attempts == 2 else 11)
            if download_attempts == 2:
                self.assertIn("--settings ", commands[1])
                self.assertIn("--strict-checksums", commands[1])

    def test_identical_revision_with_directional_timing_skips_collection(self):
        primary = {"verdict": "regression", "manifest_sha256": "a" * 64}
        (self.root / "report.json").write_text(json.dumps(primary))
        diagnose(
            {"workload_id": "control"},
            self.root,
            {},
            dict(baseline="same", candidate="same"),
            None,
            None,
            None,
        )
        result = json.loads((self.root / "diagnosis.json").read_bytes())
        self.assertEqual((result["primary_verdict"], result["status"]), ("regression", "skipped"))
        self.assertFalse((self.root / "diagnostics").exists())
        self.assertEqual(json.loads((self.root / "report.json").read_bytes()), primary)

    def test_reject_shared_resources(self):
        for path, override in [
            (("volumes", "data"), {"name": "live-orders"}),
            (("volumes", "data"), {"external": True}),
            (("volumes", "data"), {"driver_opts": {"device": "/production"}}),
            (("networks", "default"), {"name": "production"}),
            (("services", "app"), {"network_mode": "host"}),
            (("services", "app"), {"container_name": "my-server"}),
            (("services", "app"), {"volumes_from": ["db"]}),
            (("services", "app"), {"privileged": True}),
            (("services", "app"), {"volumes": [{"type": "bind", "source": "/var/run/docker.sock"}]}),
            (("services", "app", "build"), {"tags": ["developer:latest"]}),
            (("services", "app", "build"), {"context": str(self.root)}),
            (("services", "db"), {"healthcheck": {"test": ["NONE"]}}),
            (("services",), {"worker": {}}),
        ]:
            with self.subTest(path=path, override=override):
                model = copy.deepcopy(self.model)
                target = model
                for key in path:
                    target = target[key]
                target.update(override)
                with self.assertRaises(ValueError):
                    self.check_model(model)

    def test_paths_cannot_escape_through_symlinks(self):
        outside = self.root / "outside"
        outside.touch()
        (self.checkout / "seed.sql").symlink_to(outside)
        with self.assertRaises(ValueError):
            checked_path(self.checkout, "seed.sql")

    def test_diagnostic_export_uses_only_plan_structure(self):
        shape = plan_shape(
            {
                "Node Type": "Aggregate",
                "Output": ["'private-value'"],
                "Plans": [
                    {
                        "Node Type": "Index Scan",
                        "Schema": "public",
                        "Relation Name": "orders",
                        "Index Name": "orders_by_customer",
                        "Index Cond": "(customer = 'private-value')",
                        "Alias": "private-value",
                        "Filter": "private-value",
                        "Output": ["private-value"],
                    }
                ],
            }
        )
        self.assertEqual(relations(shape), {"public.orders"})
        self.assertEqual(
            shape["children"][0],
            {
                "node": "Index Scan",
                "schema": "public",
                "relation": "orders",
                "index": "orders_by_customer",
            },
        )
        self.assertNotIn("private-value", json.dumps(shape))

    def test_config_selects_one_backend(self):
        example = Path(__file__).resolve().parents[1] / "examples/compose-study/spe.json"
        config = json.loads(example.read_text())
        path = self.root / "spe.json"
        for overrides in (
            {"start": ["server"]},
            {"build": []},
            {"compose": {**config["compose"], "file": "../live.yaml"}},
            {"compose": {**config["compose"], "app_port": 0}},
        ):
            path.write_text(json.dumps({**config, **overrides}))
            with self.assertRaises(StudyError):
                load_config(path)


if __name__ == "__main__":
    unittest.main()

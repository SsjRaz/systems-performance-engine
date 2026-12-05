"""Exercise the owned-resource boundary before any Docker operation can mutate state."""

import copy
import json
from pathlib import Path
import sys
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

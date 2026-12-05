"""Exercise discovery, dependency checks and safety through the shipped binary."""

import argparse
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import unittest


class Onboarding(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.git("init", "-q")
        self.config = self.root / "spe.json"

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.root, check=True)

    def add(self, name, data):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data)
        self.git("add", "--", name)
        return path

    def cli(self, *args, ok=True, env=None):
        p = subprocess.run([engine, *args], cwd=self.root, env=env, text=True, capture_output=True)
        self.assertEqual(p.returncode, 0 if ok else 2, p.stdout + p.stderr)
        return p.stdout + p.stderr

    def local(self, directory="."):
        paths = Path(directory)
        self.add(paths / "build.gradle", "plugins { id 'org.springframework.boot' }")
        wrapper = self.add(paths / "gradlew", "#!/bin/sh\ntouch DISCOVERY_EXECUTED\n")
        wrapper.chmod(0o755)
        self.add(
            paths / "src/main/java/X.java",
            '@RestController @RequestMapping("/api") class X { @GetMapping("/orders") int orders(){return 1;} }',
        )

    def test_gradle_and_context(self):
        self.local()
        self.add("src/main/resources/application.properties", "server.servlet.context-path=/store")
        out = self.cli("init", "--expect-fields", '{"":1}')
        cfg = json.loads(self.config.read_text())
        self.assertIn("Detected file  gradlew", out)
        self.assertEqual(cfg["endpoint"], "/store/api/orders")
        self.assertEqual(cfg["build"][0], ["./gradlew", "--no-daemon", "bootJar"])
        self.assertEqual(cfg["readiness"]["path"], cfg["endpoint"])
        self.assertIn("already exists", self.cli("init", ok=False))
        self.assertFalse((self.root / "DISCOVERY_EXECUTED").exists())

    def test_ambiguous_and_incomplete(self):
        self.local("a")
        self.local("b")
        self.assertIn("--project", self.cli("init", ok=False))
        (self.root / "a/src/main/java/X.java").unlink()
        self.add(
            "a/openapi.json", '{"openapi":"3.0.0","paths":{"/write":{"post":{}},"/unknown":{"get":{}}}}'
        )
        out = self.cli("init", "--project", "a", "--expect-fields", '{"":1}', ok=False)
        self.assertIn("--endpoint", out)
        self.assertFalse(self.config.exists())
        self.add(
            "a/openapi.json",
            '{"openapi":"3.0.0","paths":{"/read":{"get":{"responses":{"200":{"description":"ok"}}}}}}',
        )
        self.assertIn("--expect-fields", self.cli("init", "--project", "a", ok=False))
        self.cli("init", "--project", "a", "--expect-sha256", "a" * 64)
        self.assertEqual(json.loads(self.config.read_text())["endpoint"], "/read")

    def test_database_and_secret(self):
        self.local()
        self.add(
            "src/main/resources/application.properties",
            "spring.datasource.url=jdbc:postgresql://sensitive.example/prod\nspring.datasource.password=never-print-this",
        )
        out = self.cli("init", ok=False)
        self.assertIn("isolated environment", out)
        self.assertNotIn("never-print-this", out)
        self.assertNotIn("sensitive.example", out)
        self.assertFalse(self.config.exists())

    def test_external_spring_config_and_required_parameter(self):
        self.local()
        path = self.add(
            "config/site/application.properties", "spring.config.import=https://private.example"
        )
        self.assertIn("isolated environment", self.cli("init", ok=False))
        path.unlink()
        self.add(
            "src/main/java/X.java",
            '@RestController class X { @GetMapping("/read") int read(@RequestParam int id) {return id;} }',
        )
        self.assertIn("--endpoint", self.cli("init", "--expect-fields", '{"":1}', ok=False))

    def test_manual_doctor(self):
        cfg = json.loads((examples / "git-study/spe.json").read_text())
        self.config.write_text(json.dumps(cfg))
        self.cli("doctor")
        cfg["measurement"]["requests"] = 0
        self.config.write_text(json.dumps(cfg))
        self.assertIn("requests", self.cli("doctor", ok=False))
        cfg["measurement"]["requests"] = 3
        cfg["expected_response"] = {"fields": {"bad": "never-print-this"}}
        self.config.write_text(json.dumps(cfg))
        self.assertNotIn("never-print-this", self.cli("doctor", ok=False))
        cfg["expected_response"] = {"sha256": "f" * 64}
        cfg["build"] = [["missing-spe-test-tool"]]
        self.config.write_text(json.dumps(cfg))
        self.assertIn("missing-spe-test-tool", self.cli("doctor", ok=False))

    def test_compose(self):
        if not compose:
            self.skipTest("enable SPE_TEST_COMPOSE to exercise the real Docker CLI")
        shutil.copytree(examples / "compose-study", self.root, dirs_exist_ok=True)
        self.config.unlink()
        self.git("add", ".")
        args = ("init", "--endpoint", "/customers/42/summary", "--expect-fields", '{"/orders":240}')
        manifest = self.root / "compose.yaml"
        original = manifest.read_text()
        manifest.write_text(original.replace("jdbc:postgresql://db:", "jdbc:postgresql://outside:"))
        self.assertIn("disposable PostgreSQL", self.cli(*args, ok=False))
        manifest.write_text(
            original.replace(
                "      SPRING_DATASOURCE_USERNAME:",
                "      SPRING_APPLICATION_JSON: '{}'\n      SPRING_DATASOURCE_USERNAME:",
            )
        )
        self.assertIn("alternate Spring datasource", self.cli(*args, ok=False))
        manifest.write_text(original.replace("    build: .", "    build: .\n    container_name: shared"))
        self.assertIn("unsupported", self.cli(*args, ok=False))
        manifest.write_text(original)
        (self.root / "db/seed.sql").rename(self.root / "db/input.sql")
        self.assertIn("--seed-sql", self.cli(*args, ok=False))
        self.git("add", "db/input.sql")
        self.cli(*args, "--seed-sql", "db/input.sql")
        cfg = json.loads(self.config.read_text())
        self.assertEqual(cfg["readiness"]["path"], "/ready")
        self.assertTrue(cfg["compose"]["verify_spring_datasource"])
        self.assertNotIn("fixture-only", self.config.read_text())
        self.cli("doctor")
        env = dict(os.environ, DOCKER_HOST="unix:///spe-onboarding-no-such-socket")
        env.pop("DOCKER_CONTEXT", None)
        self.assertIn("Docker daemon", self.cli("doctor", ok=False, env=env))
        with socket.socket(socket.AF_UNIX) as inactive:
            endpoint = str(self.root / "inactive.sock")
            inactive.bind(endpoint)
            env["DOCKER_HOST"] = "unix://" + endpoint
            self.assertIn("Docker daemon", self.cli("doctor", ok=False, env=env))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--engine", required=True, type=Path)
    parser.add_argument("--compose", action="store_true")
    args = parser.parse_args()
    engine, compose = args.engine.resolve(), args.compose
    examples = Path(__file__).resolve().parents[1] / "examples"
    unittest.main(argv=[__file__], verbosity=2)

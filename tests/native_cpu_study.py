"""Run the public diagnosis CLI against a foreground ELF using its own access log."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
FIXTURE = HERE.parent / "benchmarks/cpu-profile"
sys.path.insert(0, str(FIXTURE))
import fixture


def run(engine, evidence):
    with tempfile.TemporaryDirectory(prefix="spe-native-fixture-") as tmp:
        repo = Path(tmp) / "source"
        repo.mkdir()

        def git(*args):
            env = dict(
                os.environ,
                GIT_AUTHOR_DATE="2025-12-01T12:00:00Z",
                GIT_COMMITTER_DATE="2025-12-01T12:00:00Z",
            )
            return subprocess.check_output(["git", *args], cwd=repo, text=True, env=env).strip()

        inputs = fixture.dataset(repo)
        for filename in ("catalog.cpp", "catalog.hpp"):
            shutil.copyfile(FIXTURE / filename, repo / filename)
        shutil.copyfile(HERE / "cpu_study_target.cpp", repo / "server.cpp")
        cfg = dict(
            schema_version=1,
            workload_id="public-freight-quote",
            build=[
                [
                    "c++",
                    "-std=c++20",
                    "-g",
                    "-O2",
                    "-fno-omit-frame-pointer",
                    "-Wl,--build-id=sha1",
                    "server.cpp",
                    "catalog.cpp",
                    "-o",
                    "target",
                ]
            ],
            start=["./target", "{port}"],
            readiness={"path": "/quote"},
            endpoint="/quote",
            expected_response={"sha256": inputs["response_sha256"]},
            native_cpu=dict(dataset_file="parcels.txt", receipt_suffix="GET /quote 200"),
            measurement=dict(
                pairs=6,
                requests=640,
                concurrency=1,
                timeout_ms=3000,
                metric="mean_latency_ms",
                meaningful_change_percent=25,
                seed=17,
            ),
        )
        (repo / "spe.json").write_text(json.dumps(cfg))
        git("init", "-qb", "main")
        git("config", "user.name", "SPE CPU fixture")
        git("config", "user.email", "fixture@example.invalid")
        git("add", ".")
        git("commit", "-qm", "Index the shipping rate table")
        git("switch", "-qc", "candidate")
        git("apply", str(FIXTURE / "linear-lookup.patch"))
        git("commit", "-qam", "Scan the shipping rate table for each parcel")

        def study(name, env=None):
            out = evidence / name
            subprocess.run(
                [
                    engine,
                    "study",
                    "--baseline",
                    "main",
                    "--candidate",
                    "HEAD",
                    "--diagnose",
                    "--output",
                    out,
                ],
                cwd=repo,
                env=env,
                check=True,
                timeout=240,
            )
            assert json.loads((out / "report.json").read_bytes())["verdict"] == "regression"
            return json.loads((out / "diagnosis.json").read_bytes())

        doc = study("native")
        assert doc["status"] == "observed", doc
        report = json.loads((evidence / "native/cpu-report.json").read_bytes())
        assert report["suspects"] and "freight::lookup_rate" in report["suspects"][0]["symbol"], report
        assert all(w["completed_operations"] == 641 for w in doc["windows"])
        replay = subprocess.check_output(
            [engine, "profile-diff", evidence / "native/cpu-profile.json", "--json", "-"]
        )
        assert json.loads(replay) == report
        missing = study("unsupported", dict(os.environ, SPE_LIBPROFILER="/missing-spe-libprofiler"))
        assert missing["status"] == "unsupported" and not (evidence / "unsupported/diagnostics").exists()
        cfg["native_cpu"]["receipt_suffix"] = "GET /other 200"
        (repo / "spe.json").write_text(json.dumps(cfg))
        bad = study("mismatch")
        assert bad["status"] == "inconclusive" and "receipts" in bad["summary"], bad
        assert not (evidence / "mismatch/cpu-report.json").exists()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--engine", required=True, type=Path)
    parser.add_argument("--artifacts", required=True, type=Path)
    args = parser.parse_args()
    args.artifacts.mkdir(parents=True, exist_ok=True)
    destination = Path(tempfile.mkdtemp(dir=args.artifacts)).resolve()
    print("Native CPU study evidence in", destination, flush=True)
    run(args.engine.resolve(), destination)

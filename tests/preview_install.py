"""Exercise an installed package in a fresh application checkout using its shipped example."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import traceback


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("docs", type=Path)
    parser.add_argument("--spe", default="spe")
    parser.add_argument("--git", default="git", help="Git for preparing the test application")
    parser.add_argument("--two-revisions", action="store_true", help="also exercise packaged YAML discovery and distinct revisions")
    args = parser.parse_args()
    docs = args.docs.resolve()
    identity = dict(line.split("=", 1) for line in (docs / "BUILD-INFO").read_text().splitlines())
    with tempfile.TemporaryDirectory(prefix="spe installed ") as tmp:
        repo = Path(tmp) / "application"
        shutil.copytree(docs / "git-study", repo)

        def run(*argv, output=False):
            cmd = {"spe": args.spe, "git": args.git}.get(argv[0], argv[0])
            result = subprocess.run([cmd, *argv[1:]], cwd=repo, text=True, capture_output=True, timeout=300)
            if result.returncode:
                detail = result.stdout[-1700:] + result.stderr[-1700:]
                if argv[:2] == ("spe", "study"):
                    status = out / "status.json"
                    if status.exists():
                        record = json.loads(status.read_bytes())
                        detail += "\n" + str(record.get("error", ""))
                raise RuntimeError(f"{argv[:2]} exited {result.returncode}\n{detail}")
            if not output:
                print(result.stdout, end="")
            return result.stdout

        assert run("spe", "--version", output=True).strip() == "Systems Performance Engine " + identity["version"]
        assert "--expect-fields" in run("spe", "init", "--help", output=True)
        replay = Path(tmp) / "example"
        replay.mkdir()
        run("tar", "-xf", docs / "automated-diagnosis-linux.tar.gz", "-C", replay)
        study = replay / "automated-diagnosis" / "postgres" / "regression"
        reproduced = json.loads(run("spe", "analyze", study / "manifest.json", "--json", "-", output=True))
        assert reproduced["verdict"] == "regression"
        assert reproduced == json.loads((study / "report.json").read_bytes())
        run("git", "init", "-q")
        if args.two_revisions:
            # YAML-only discovery verifies PyYAML through the installed CLI.
            (repo / "build.gradle").write_text("plugins { id 'org.springframework.boot' }\n")
            (repo / "openapi.yaml").write_text(
                "openapi: 3.0.0\npaths:\n  /lookup:\n    get:\n      responses:\n        '200': {}\n"
            )
        run("git", "config", "user.name", "Package test")
        run("git", "config", "user.email", "test@example.invalid")
        run("git", "add", ".")
        run("git", "-c", "commit.gpgsign=false", "commit", "-qm", "Installed example")
        baseline = run("git", "rev-parse", "HEAD", output=True).strip()
        if args.two_revisions:
            generated = Path(tmp) / "discovered.json"
            run("spe", "init", "--config", generated, "--expect-fields", '{"/answer":42}')
            assert json.loads(generated.read_bytes())["endpoint"] == "/lookup"
            (repo / "service" / "cost.py").write_text("DELAY_MS = 5\n")
            run("git", "-c", "commit.gpgsign=false", "commit", "-qam", "Change catalog revision")
        candidate = run("git", "rev-parse", "HEAD", output=True).strip()
        if args.two_revisions:
            assert baseline != candidate
        run("spe", "doctor")
        out = Path(tmp) / "result"
        run("spe", "study", "--baseline", baseline, "--candidate", candidate, "--diagnose", "--output", out)
        report = json.loads((out / "report.json").read_bytes())
        assert json.loads(run("spe", "analyze", out / "manifest.json", "--json", "-", output=True)) == report
        assert (report["baseline_version"], report["candidate_version"]) == (baseline, candidate)
        diagnosis = json.loads((out / "diagnosis.json").read_bytes())
        expected_status = "unsupported" if args.two_revisions and report["verdict"] == "regression" else "skipped"
        assert diagnosis["status"] == expected_status
        assert json.loads((out / "status.json").read_bytes())["state"] == "complete"
        cfg = json.loads((repo / "spe.json").read_bytes())["measurement"]
        runs = sorted(out.glob("pair-*.json"))
        assert len(runs) == 2 * cfg["pairs"]
        for path in runs:
            result = json.loads(path.read_bytes())
            assert result["counts"]["successes"] == cfg["requests"]
            assert result["verification"]["status"] == "passed"
            revision = result["engine"]["source_revision"]
            assert len(revision) >= 7 and identity["source_commit"].startswith(revision), (
                f"Binary recorded {revision}, package recorded {identity['source_commit']}"
            )
        assert not run("git", "status", "--porcelain", output=True)
        print(f"Installed CLI verified {len(runs)} preflights and {len(runs) * cfg['requests']} timed GETs.")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        if os.environ.get("GITHUB_ACTIONS") == "true":
            # Only the shipped, public fixture is run here.
            detail = traceback.format_exc()[-3500:].replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
            print("::error title=Installed preview verification::" + detail, flush=True)
        raise

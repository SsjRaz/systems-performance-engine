"""Exercise an installed package in a fresh application checkout using its shipped example."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import traceback


def main():
    docs = Path(sys.argv[1]).resolve()
    identity = dict(line.split("=", 1) for line in (docs / "BUILD-INFO").read_text().splitlines())
    with tempfile.TemporaryDirectory(prefix="spe installed ") as tmp:
        repo = Path(tmp) / "application"
        shutil.copytree(docs / "git-study", repo)

        def run(*argv, output=False):
            result = subprocess.run(argv, cwd=repo, text=True, capture_output=True)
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
        run("git", "add", ".")
        run("git", "-c", "user.name=Package test", "-c", "user.email=test@example.invalid",
            "-c", "commit.gpgsign=false", "commit", "-qm", "Installed example")
        run("spe", "doctor")
        out = Path(tmp) / "result"
        run("spe", "study", "--baseline", "HEAD", "--candidate", "HEAD", "--diagnose", "--output", out)
        report = json.loads((out / "report.json").read_bytes())
        assert json.loads(run("spe", "analyze", out / "manifest.json", "--json", "-", output=True)) == report
        assert json.loads((out / "diagnosis.json").read_bytes())["status"] == "skipped"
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

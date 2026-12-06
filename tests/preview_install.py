"""Exercise an installed package in a fresh application checkout using its shipped example."""

import http.client
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import traceback
import time


def inspect_readiness(repo):
    """Collect a stack and a native receipt for the public example after a startup failure."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    # The fixture runs normally; the timer records where its single startup thread waits.
    wrapper = ("import faulthandler,runpy,sys; faulthandler.dump_traceback_later(3); "
               "sys.argv=sys.argv[1:]; runpy.run_path(sys.argv[0],run_name='__main__')")
    started = time.monotonic()
    with tempfile.TemporaryFile() as log:
        proc = subprocess.Popen([sys.executable, "-c", wrapper, "service", str(port)],
                                cwd=repo, stdout=log, stderr=subprocess.STDOUT)
        observation = "Python HTTP client could not connect within 12s"
        try:
            while proc.poll() is None and time.monotonic() - started < 12:
                client = http.client.HTTPConnection("127.0.0.1", port, timeout=0.5)
                try:
                    client.request("GET", "/ready")
                    observation = f"Python HTTP {client.getresponse().status} after {time.monotonic()-started:.2f}s"
                    break
                except OSError:
                    time.sleep(0.1)
                finally:
                    client.close()
            probe = subprocess.run(["spe", f"http://127.0.0.1:{port}/ready", "--requests", "1",
                                    "--timeout-ms", "1000", "--json", "-"], capture_output=True, text=True)
            receipt = json.loads(probe.stdout) if probe.stdout else {}
            observation += f"; native HTTP {receipt.get('http_status_counts')}, transport {receipt.get('transport_error_counts')}"
        finally:
            proc.terminate()
            proc.wait(timeout=5)
        log.seek(0)
        return observation + "\n" + log.read().decode(errors="replace")[-1000:]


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
                        if "readiness timed out" in record.get("error", ""):
                            detail += "\n" + inspect_readiness(repo)
                raise RuntimeError(f"{argv[:2]} exited {result.returncode}\n{detail}")
            if not output:
                print(result.stdout, end="")
            return result.stdout

        assert run("spe", "--version", output=True).strip() == "Systems Performance Engine " + identity["version"]
        assert "--expect-fields" in run("spe", "init", "--help", output=True)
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

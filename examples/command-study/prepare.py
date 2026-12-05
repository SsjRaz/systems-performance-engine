"""Make the two reproducible C++ fixture commits in a new directory."""

import argparse
import os
from pathlib import Path
import shutil
import subprocess


def prepare(destination):
    destination.mkdir(mode=0o700)
    source = Path(__file__).resolve().parent
    for filename in ("lookup.cpp", "queries.txt", "spe.json"):
        shutil.copyfile(source / filename, destination / filename)
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_AUTHOR_NAME="SPE fixture",
        GIT_AUTHOR_EMAIL="fixture@example.invalid",
        GIT_COMMITTER_NAME="SPE fixture",
        GIT_COMMITTER_EMAIL="fixture@example.invalid",
        GIT_AUTHOR_DATE="2026-01-01T00:00:00Z",
        GIT_COMMITTER_DATE="2026-01-01T00:00:00Z",
    )

    def git(*args):
        return subprocess.check_output(
            ["git", "-c", "core.hooksPath=" + os.devnull, *args], cwd=destination, env=env, text=True
        ).strip()

    git("init", "-q", "--template=", "--object-format=sha1", "-b", "main")
    git("add", "--", "lookup.cpp", "queries.txt", "spe.json")
    git("commit", "-qm", "Search sorted keys with binary search")
    baseline = git("rev-parse", "HEAD")
    git("switch", "-qc", "linear")
    algorithm = destination / "lookup.cpp"
    algorithm.write_text(
        algorithm.read_text().replace(
            "std::binary_search(keys.begin(), keys.end(), key)",
            "std::find(keys.begin(), keys.end(), key) != keys.end()",
        )
    )
    git("commit", "-qam", "Scan sorted keys linearly for the same membership queries")
    return baseline, git("rev-parse", "HEAD")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("new_directory", type=Path)
    args = parser.parse_args()
    print(*prepare(args.new_directory), sep="\n")

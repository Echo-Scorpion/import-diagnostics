"""Run the local release-readiness checks. Never publish a package."""

import subprocess
import sys
from importlib.util import find_spec
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OWN = ["app.py", "hatch_build.py", "import_diagnostics", "demo", "tests", "tools"]


def run(*args):
    print("Running", *args, flush=True)
    subprocess.run([sys.executable, "-B", *args], cwd=ROOT, check=True)


def main():
    if sys.version_info < (3, 13):
        raise SystemExit("Use Python 3.13 or later.")
    for dep in ("openpyxl", "ruff", "build", "hatchling", "pip"):
        if not find_spec(dep):
            raise SystemExit("Install the quality requirements first. Missing " + dep)
    run("-m", "ruff", "check", *OWN)
    run("-m", "ruff", "format", "--check", *OWN)
    run("verify.py")
    run("verify.py", "--run", sys.executable, "app.py")
    run("prototype/trial.py")
    run("-m", "unittest", "discover", "-s", "prototype", "-v")
    run("-m", "unittest", "discover", "-s", "tests", "-v")
    run("tools/check_dist.py", "--build")


if __name__ == "__main__":
    main()

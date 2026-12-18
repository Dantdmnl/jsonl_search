"""Run the same checks as CI: ruff, the tests, and the launcher smoke tests for this platform.

    python scripts/check.py              everything that can run here
    python scripts/check.py --quick      ruff and the tests only
    python scripts/check.py --docs       also the strict documentation build

Install the tools first with `python -m pip install -e ".[dev,docs]"`, in the same
environment as the Python that runs this script.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import sysconfig
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WINDOWS = os.name == "nt"


def _steps(quick: bool, docs: bool) -> list[tuple[str, list[str]]]:
    py = sys.executable
    steps = [
        ("ruff", [py, "-m", "ruff", "check", "."]),
        ("tests", [py, "-B", "-m", "unittest", "discover", "-s", "tests"]),
    ]
    if not quick:
        if WINDOWS:
            for shell, name in (("powershell", "Windows PowerShell 5.1"), ("pwsh", "PowerShell 7")):
                if shutil.which(shell):
                    args = [shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", r"tests\launcher_smoke.ps1"]
                    steps.append((f"launcher, {name}", args))
        elif shutil.which("bash"):
            steps.append(("launcher, bash", ["bash", "tests/launcher_smoke.sh"]))
    if docs:
        exe = Path(sysconfig.get_path("scripts")) / ("zensical.exe" if WINDOWS else "zensical")
        # No --clean here: Zensical would empty all of .cache/, including the ruff and coverage
        # caches. CI starts from a fresh checkout and does use --clean.
        steps.append(("docs", [str(exe), "build", "--strict"]))
    return steps


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the same checks as CI.")
    parser.add_argument("--quick", action="store_true", help="ruff and the tests only")
    parser.add_argument("--docs", action="store_true", help="also build the documentation strictly")
    args = parser.parse_args(argv)

    results = []
    for name, cmd in _steps(args.quick, args.docs):
        print(f"\n== {name}: {' '.join(cmd)}", flush=True)
        start = time.monotonic()
        try:
            code = subprocess.call(cmd, cwd=ROOT)
        except FileNotFoundError as exc:
            print(f"cannot run: {exc}")
            code = 127
        results.append((name, code, time.monotonic() - start))

    print("\n== summary")
    for name, code, seconds in results:
        print(f"  {'ok  ' if code == 0 else 'FAIL'}  {name} ({seconds:.0f}s)")
    failed = [name for name, code, _ in results if code != 0]
    if not args.quick and not WINDOWS and not shutil.which("bash"):
        print("  skipped: launcher smoke test (no bash)")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

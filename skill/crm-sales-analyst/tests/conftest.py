"""Shared test helpers.

Tests drive the scripts as real CLIs (`sys.executable scripts/x.py ...`) so
the JSON-on-stdout / errors-on-stderr / exit-code contract is what is tested.
subprocess is used here, in tests only; the static test checks that no file
under scripts/ uses it.
"""

import json
import os
import subprocess
import sys

import pytest

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(SKILL_DIR, "scripts")
FIXTURES = os.path.join(SKILL_DIR, "tests", "fixtures")

# Make scripts importable for unit-level tests (e.g. parse helpers).
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)


class Result:
    def __init__(self, proc):
        self.code = proc.returncode
        self.stdout = proc.stdout
        self.stderr = proc.stderr
        try:
            self.json = json.loads(proc.stdout) if proc.stdout.strip() else None
        except json.JSONDecodeError:
            self.json = None

    def __repr__(self):
        return f"<Result code={self.code} stderr={self.stderr[:500]!r}>"


def run_script(name, *args, cwd=None):
    proc = subprocess.run(
        [sys.executable, os.path.join(SCRIPTS, name), *map(str, args)],
        capture_output=True, text=True, encoding="utf-8", cwd=cwd,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )
    return Result(proc)


@pytest.fixture
def run():
    return run_script


def fixture_path(name):
    return os.path.join(FIXTURES, name)

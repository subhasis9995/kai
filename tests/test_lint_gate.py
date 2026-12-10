"""Ratchet: the async/blocking lint count may only go down. Target 0 (AS-12 flips this to a hard failure)."""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / "src" / "tools" / "lint_baseline.txt"


def test_async_lint_does_not_regress():
    r = subprocess.run([sys.executable, "-m", "ruff", "check", "src/backend", "--output-format", "json", "--no-cache"],
                       capture_output=True, text=True, cwd=ROOT)
    n = len(json.loads(r.stdout or "[]"))
    allowed = int(BASELINE.read_text().strip())
    assert n <= allowed, f"{n} lint violations > baseline {allowed}: fix them (or, if you fixed some, lower {BASELINE.name})"

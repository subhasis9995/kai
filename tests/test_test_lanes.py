"""Tests for test lane configuration and test_lane runner (RT-03, PRT-03)."""
import subprocess
import sys
from pathlib import Path


def test_test_lanes_markers_registered():
    root = Path(__file__).parent.parent
    pyproject = (root / "pyproject.toml").read_text(encoding="utf-8")
    assert "fast: " in pyproject
    assert "subsystem: " in pyproject
    assert "integration: " in pyproject


def test_test_lane_script_exists():
    root = Path(__file__).parent.parent
    script = root / "src" / "tools" / "test_lane.py"
    assert script.exists()


def test_test_lane_fast_run():
    root = Path(__file__).parent.parent
    cmd = [sys.executable, str(root / "src" / "tools" / "test_lane.py"), "--dry-run", "fast"]
    res = subprocess.run(cmd, capture_output=True, text=True, cwd=root)
    assert res.returncode == 0
    assert "pytest" in res.stdout
    assert "fast" in res.stdout

#!/usr/bin/env python
"""Stratified test lane runner (RT-03, PRT-03).

Usage:
  python src/tools/test_lane.py fast         # Fast in-memory unit tests (< 5s)
  python src/tools/test_lane.py subsystem    # Unit + subsystem tests (< 30s)
  python src/tools/test_lane.py integration  # Real local models / external subprocesses
  python src/tools/test_lane.py full         # Complete offline test suite
  python src/tools/test_lane.py matrix       # Run all lanes with timing and report
"""
import argparse
import subprocess
import sys
import time
from pathlib import Path

LANES = {
    "fast": "fast and not slow and not live",
    "subsystem": "(fast or subsystem) and not live",
    "integration": "integration and not live",
    "full": "not live",
}


def find_fast_test_files() -> list[str]:
    test_dir = Path("tests")
    if not test_dir.exists():
        return []
    fast_files = []
    for p in sorted(test_dir.glob("test_*.py")):
        try:
            content = p.read_text(encoding="utf-8", errors="ignore")
            if "pytest.mark.fast" in content:
                fast_files.append(str(p))
        except OSError:
            pass
    return fast_files


def build_command(lane: str, extra_args: list[str]) -> list[str]:
    cmd = [sys.executable, "-m", "pytest"]
    if lane in LANES:
        cmd.extend(["-m", LANES[lane]])
    has_target = any(a.endswith(".py") or Path(a).is_dir() for a in extra_args)
    if lane == "fast" and not has_target:
        fast_files = find_fast_test_files()
        if fast_files:
            cmd.extend(fast_files)
    cmd.extend(extra_args)
    return cmd


def run_lane(lane: str, extra_args: list[str], dry_run: bool = False) -> int:
    cmd = build_command(lane, extra_args)
    print(f"=== Running test lane [{lane}]: {' '.join(cmd)} ===")
    if dry_run:
        return 0
    t0 = time.monotonic()
    res = subprocess.run(cmd)
    elapsed = time.monotonic() - t0
    rc = 0 if res.returncode == 5 else res.returncode
    code_str = f"{res.returncode} (empty)" if res.returncode == 5 else str(res.returncode)
    print(f"=== Lane [{lane}] finished in {elapsed:.2f}s with code {code_str} ===\n")
    return rc


def run_matrix(extra_args: list[str], dry_run: bool = False) -> int:
    results = {}
    total_rc = 0
    for lane in ["fast", "subsystem", "integration"]:
        t0 = time.monotonic()
        rc = run_lane(lane, extra_args, dry_run=dry_run)
        elapsed = time.monotonic() - t0
        results[lane] = (rc, elapsed)
        if rc != 0:
            total_rc = rc
    print("\n================ TEST MATRIX SUMMARY ================")
    for lane, (rc, elapsed) in results.items():
        status = "PASSED" if rc == 0 else f"FAILED (code {rc})"
        print(f"  {lane.ljust(15)} : {status.ljust(15)} in {elapsed:.2f}s")
    print("=====================================================")
    return total_rc


def main() -> int:
    parser = argparse.ArgumentParser(description="Stratified test lane runner for Kai.")
    parser.add_argument("--dry-run", action="store_true", help="Print command without running")
    parser.add_argument("lane", choices=["fast", "subsystem", "integration", "full", "matrix"], default="fast", nargs="?")
    args, extra = parser.parse_known_args()

    extra_args = [a for a in extra if a != "--"]
    if args.lane == "matrix":
        return run_matrix(extra_args, dry_run=args.dry_run)
    return run_lane(args.lane, extra_args, dry_run=args.dry_run)


if __name__ == "__main__":
    sys.exit(main())

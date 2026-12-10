"""H-X2 / HF-21: debt ratchet.

Counts @aio.dual and except Exception occurrences across src/kai.
Lower these when you clean up; never raise.
"""
import re
from pathlib import Path

# Lower these when you clean up; never raise.
# Baselines from PH-00 / PH-28 hardening.
BASELINE_DUAL = 317   # PTR-22: +7 thread tools (the 7 note and goal tools they replace are gone, but the thread family is larger)
BASELINE_EXCEPT = 422   # current count; lower it whenever a broad handler is narrowed


def _src_kai_files() -> list[Path]:
    root = Path(__file__).resolve().parent.parent / "src" / "backend" / "kai"
    return sorted(root.rglob("*.py"))


def count_pattern(pattern: str) -> int:
    rx = re.compile(pattern)
    total = 0
    for p in _src_kai_files():
        content = p.read_text(encoding="utf-8")
        total += len(rx.findall(content))
    return total


def test_dual_ratchet():
    count = count_pattern(r"@aio\.dual")
    assert count <= BASELINE_DUAL, f"@aio.dual count {count} exceeded baseline {BASELINE_DUAL}"


def test_except_exception_ratchet():
    count = count_pattern(r"except Exception")
    assert count <= BASELINE_EXCEPT, f"except Exception count {count} exceeded baseline {BASELINE_EXCEPT}"

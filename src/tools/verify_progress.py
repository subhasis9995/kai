"""Progress verifier (C-T2): lines marked done (`[x]`) must reference things that really exist.

Scans `docs/tasks/PROGRESS.md`, `docs/tasks/TASKS.md` and every `docs/tasks/TASKS-*.md` for
`[x]`-marked lines, pulls out backtick-quoted spans that look like a file path (optionally with a
`::name` pytest-node suffix or a `#Lnn` line anchor), and checks each one resolves on disk. A
`::name` suffix additionally checks that a `def`/`class` with that leaf name exists in the file.

A line ending in `<!-- verify:skip reason -->` is exempt from checking (the reason is required, for
the record - this is meant to be rare: a handful of docs that quote a symbol from another project,
not a way to silence a real miss).

Usage: `python tools/verify_progress.py` (exit 0 = every claim resolved, 1 = at least one did not).
"""
import functools
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DONE_LINE = re.compile(r"^\s*-\s*\[x\]\s")
SKIP = re.compile(r"<!--\s*verify:skip\b.*-->\s*$")
BACKTICK = re.compile(r"`([^`]+)`")
_IGNORE_DIRS = {".git", ".venv", "node_modules", "__pycache__", "dist", "build", ".pytest_cache", ".ruff_cache"}

# A claim worth checking: a real-looking path (word chars/dots/slashes, a known extension),
# optionally followed by ::name (a pytest node id / dotted symbol) or #Lnn (a line anchor).
PATH_LIKE = re.compile(
    r"^(?P<path>[\w./\-]+\.(?:py|md|tsx?|jsx?|json|toml|ya?ml))(?:::(?P<node>[\w.]+))?(?:#L\d+(?:-L?\d+)?)?$"
)


def find_progress_files() -> list[Path]:
    files = []
    progress = ROOT / "docs/tasks/PROGRESS.md"
    if progress.exists():
        files.append(progress)
    tasks = ROOT / "docs/tasks/TASKS.md"
    if tasks.exists():
        files.append(tasks)
    files.extend(sorted((ROOT / "docs/tasks").glob("TASKS-*.md")))
    return files


def extract_claims(text: str) -> list[str]:
    """Backtick spans on `[x]`-marked lines that are not exempted by a verify:skip comment."""
    claims = []
    for ln in text.splitlines():
        if not DONE_LINE.match(ln):
            continue
        if SKIP.search(ln):
            continue
        claims.extend(BACKTICK.findall(ln))
    return claims


def _node_exists(path: Path, node: str) -> bool:
    """Best-effort: the leaf name of a dotted/::-separated node id appears as a def/class in the file."""
    leaf = node.split(".")[-1].split("::")[-1]
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return bool(re.search(rf"\b(?:def|class)\s+{re.escape(leaf)}\b", text))


@functools.lru_cache(maxsize=1)
def _all_files() -> tuple[Path, ...]:
    out = []
    for p in ROOT.rglob("*"):
        if p.is_dir() or any(part in _IGNORE_DIRS for part in p.parts):
            continue
        out.append(p)
    return tuple(out)


def _find_by_suffix(rel: str) -> Path | None:
    """Docs often write a bare/short filename (`caveman.py`) meaning wherever it actually lives
    (`src/kai/caveman.py`) - accept a unique suffix match instead of demanding the full path."""
    rel_norm = rel.replace("\\", "/")
    for p in _all_files():
        pp = str(p.relative_to(ROOT)).replace("\\", "/")
        if pp == rel_norm or pp.endswith("/" + rel_norm):
            return p
    return None


def resolve(claim: str) -> str | None:
    """Return None if the claim resolves (or is not a path-shaped claim at all), else a short reason."""
    m = PATH_LIKE.match(claim)
    if not m:
        return None  # prose, a CLI flag, a bare symbol: not something we can check cheaply
    rel = m.group("path")
    p = ROOT / rel
    if not p.exists():
        found = _find_by_suffix(rel)
        if found is None:
            return f"no such file: {rel}"
        p = found
    node = m.group("node")
    if node and not _node_exists(p, node):
        return f"{p.relative_to(ROOT)} exists but has no def/class named {node.split('.')[-1]!r}"
    return None


def verify(files: list[Path]) -> list[tuple[Path, str, str]]:
    """[(file, claim, reason)] for every claim in `files` that does not resolve."""
    problems = []
    for f in files:
        text = f.read_text(encoding="utf-8", errors="replace")
        for claim in extract_claims(text):
            reason = resolve(claim)
            if reason:
                problems.append((f, claim, reason))
    return problems


def main(argv=None) -> int:
    files = find_progress_files()
    problems = verify(files)
    if not problems:
        print(f"verify_progress: {len(files)} files scanned, all claims resolved")
        return 0
    for f, claim, reason in problems:
        try:
            rel = f.relative_to(ROOT)
        except ValueError:
            rel = f
        print(f"UNRESOLVED  {rel}  `{claim}`  -- {reason}")
    print(f"\n{len(problems)} unresolved claim(s). Fix the doc or the code, "
          f"or add <!-- verify:skip reason --> to the line.")
    return 1


if __name__ == "__main__":
    sys.exit(main())

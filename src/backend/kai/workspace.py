"""Scratch git workspace: the only directory the coder may edit.

Isolation rules (learned from task #5):
* every task branch starts from a clean `master`, so tasks never see each other's files;
* a task's outputs are committed to its own branch when it finishes (nothing is lost);
* the reviewer's evidence is that task's diff only, and collecting it never leaves anything staged.
"""
import subprocess
import sys
from pathlib import Path

from .build.standards import write_rules

GITIGNORE = "__pycache__/\n*.pyc\n.pytest_cache/\n.venv/\n"


def _git(ws, *args, check=True):
    return subprocess.run(["git", "-C", str(ws), "-c", "user.name=kai", "-c", "user.email=k@local", *args],  # noqa: TID251
                          check=check, capture_output=True, text=True, encoding="utf-8", errors="replace")


def _commit_all(ws, message):
    """Commit everything in the working tree on the current branch; no-op when clean."""
    _git(ws, "add", "-A")
    if _git(ws, "diff", "--cached", "--quiet", check=False).returncode != 0:
        _git(ws, "commit", "-q", "-m", message)


def ensure_workspace(path) -> Path:
    ws = Path(path)
    ws.mkdir(parents=True, exist_ok=True)
    if not (ws / ".git").exists():
        subprocess.run(["git", "init", "-q", "-b", "master", str(ws)], check=True)  # noqa: TID251
        (ws / "README.md").write_text("# Kai scratch workspace\n", encoding="utf-8")
        (ws / ".gitignore").write_text(GITIGNORE, encoding="utf-8")
        _git(ws, "add", "-A")
        _git(ws, "commit", "-q", "-m", "init")
    return ws


def prepare_task_branch(ws, task_id, base="master"):
    """Start a task from clean `base`. Unfinished leftovers are committed to their own branch first."""
    ws = Path(ws)
    _commit_all(ws, f"leftover before task {task_id}")
    _git(ws, "switch", "-q", base)
    if not (ws / ".gitignore").exists():  # older workspaces predate the ignore file
        (ws / ".gitignore").write_text(GITIGNORE, encoding="utf-8")
        _commit_all(ws, "add .gitignore")
    _git(ws, "switch", "-q", "-C", f"task/{task_id}", base)
    write_rules(ws)           # the engineering standards go where the coder CLI reads them (CLAUDE.md in the task's folder)


def finish_task(ws, task_id):
    """Persist the task's outputs on its branch."""
    _commit_all(Path(ws), f"task {task_id}")


def deleted_files(ws, base="master") -> list[str]:
    """C-H6 deletion guard: paths that existed in `base` but are missing from the working tree now. A file only
    shows up here if it was ALREADY in `base` - a file the task itself created and later removed never appears
    (it cannot be "deleted relative to base" if `base` never had it), so this needs no separate "task's own new
    files" exclusion list; that exclusion falls out of `--diff-filter=D` for free. Run before committing (i.e.
    before `finish_task`) so a caller can refuse to commit and escalate instead."""
    r = _git(ws, "diff", "--diff-filter=D", "--name-only", base, check=False)
    return [line for line in r.stdout.splitlines() if line.strip()]


def collect_evidence(ws, task_id, base="master", limit=6000) -> str:
    """This task's diff vs base + pytest output. Leaves the index exactly as it found it."""
    ws = Path(ws)
    parts = []
    _git(ws, "add", "-A")  # stage temporarily so untracked new files appear in the diff...
    try:
        for label, args in (("DIFF STAT", ["diff", "--cached", "--stat", base]), ("DIFF", ["diff", "--cached", base])):
            r = _git(ws, *args, check=False)
            parts.append(f"## {label}\n{(r.stdout or r.stderr).strip()}")
    finally:
        _git(ws, "reset", "-q", check=False)  # ...and always unstage again
    try:
        t = subprocess.run([sys.executable, "-m", "pytest", "-q", "--no-header", "-p", "no:cacheprovider"],  # noqa: TID251
                           cwd=ws, capture_output=True, text=True, timeout=120, encoding="utf-8", errors="replace")
        parts.append(f"## TEST OUTPUT\n{(t.stdout + t.stderr).strip()[-1500:]}")
    except (subprocess.TimeoutExpired, OSError) as e:
        parts.append(f"## TEST OUTPUT\nfailed to run: {e}")
    return "\n\n".join(parts)[:limit]

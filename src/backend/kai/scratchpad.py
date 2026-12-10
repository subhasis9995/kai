"""Workspace isolation for child subtasks: scratchpads, change sets and diff export (RT-07, PRT-09, PRF-42).

Every scratchpad lives under one root, `scratch_root()` (`<state>/data/scratch/<run_id>/<subtask_id>`), which is the same
root the nightly `runtime_cleanup` purges (`services.py` must call `cleanup_scratchpads(root=scratch_root(cfg.home))`).

A scratchpad can be seeded from a baseline folder. Seeding records a manifest (relative path -> sha256), and
`changes()` compares the scratchpad against it by content: a file rewritten with the same bytes is not a change, and a
seeded file that was removed is a deletion. Without a seed, every file is new.
"""
from __future__ import annotations

import difflib
import hashlib
import re
import shutil
import time
from pathlib import Path

from .paths import app_home, state_dir

_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
SKIP_DIRS = frozenset({".git", ".hg", ".svn", ".venv", "venv", "node_modules", "__pycache__", ".mypy_cache", ".pytest_cache",
                       ".ruff_cache"})
MAX_SEED_BYTES = 50 * 1024 * 1024


def scratch_root(home: Path | str | None = None) -> Path:
    """The one folder that holds every scratchpad (and that cleanup purges)."""
    return state_dir(home if home is not None else app_home()) / "data" / "scratch"


def validate_id(value: str, what: str = "id") -> str:
    """Run and subtask ids become folder names: letters, digits, `_`, `-`, `.`; no separators, no `..`."""
    s = str(value)
    if not _ID.match(s) or ".." in s:
        raise ValueError(f"invalid scratchpad {what}: {value!r}")
    return s


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def tree_files(root: Path) -> dict[str, Path]:
    """Relative posix path -> file, skipping VCS/venv/cache folders."""
    out: dict[str, Path] = {}
    if not root.exists():
        return out
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root)
        if any(part in SKIP_DIRS for part in rel.parts[:-1]) or (p.is_dir() and p.name in SKIP_DIRS):
            continue
        if p.is_file() and not p.is_symlink():
            out[rel.as_posix()] = p
    return out


class Scratchpad:
    def __init__(self, parent_run_id: str, subtask_id: str, *, root: Path | str | None = None):
        self.parent_run_id = validate_id(parent_run_id, "run id")
        self.subtask_id = validate_id(subtask_id, "subtask id")
        self.root = Path(root) if root is not None else scratch_root()
        self.scratch_dir = (self.root / self.parent_run_id / self.subtask_id).resolve()
        self.scratch_dir.mkdir(parents=True, exist_ok=True)
        self.manifest: dict[str, str] = {}   # seeded files: rel -> sha256
        self.baseline: Path | None = None

    def resolve_path(self, rel_path: str | Path) -> Path:
        """Resolve path and ensure it stays strictly within the scratchpad."""
        target = (self.scratch_dir / rel_path).resolve()
        try:
            rel = target.relative_to(self.scratch_dir)
        except ValueError as err:
            raise ValueError(f"Path outside scratchpad: {rel_path}") from err
        if not rel.parts:
            raise ValueError(f"Path is the scratchpad itself: {rel_path}")
        return target

    def seed(self, baseline_dir: Path | str, *, max_bytes: int = MAX_SEED_BYTES) -> int:
        """Copy the baseline tree in (VCS/venv/cache folders skipped) and record its manifest. Returns files copied.
        Raises `ValueError` when the tree is larger than `max_bytes` (nothing is copied)."""
        base = Path(baseline_dir).resolve()
        files = tree_files(base)
        if sum(p.stat().st_size for p in files.values()) > max_bytes:
            raise ValueError(f"baseline {base} is larger than {max_bytes} bytes; seed only the files the subtask needs")
        for rel, src in files.items():
            dst = self.resolve_path(rel)
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            self.manifest[rel] = sha256_file(dst)
        self.baseline = base
        return len(files)

    def write_file(self, rel_path: str | Path, content: str) -> Path:
        p = self.resolve_path(rel_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return p

    def read_file(self, rel_path: str | Path) -> str:
        return self.resolve_path(rel_path).read_text(encoding="utf-8")

    def delete_file(self, rel_path: str | Path) -> None:
        self.resolve_path(rel_path).unlink(missing_ok=True)

    def files(self) -> set[str]:
        """Relative posix paths of every file now in the scratchpad."""
        return set(tree_files(self.scratch_dir))

    def changes(self) -> dict[str, str | None]:
        """What this subtask changed against its seed: rel -> new sha256 (added or modified) or None (deleted)."""
        now = {rel: sha256_file(p) for rel, p in tree_files(self.scratch_dir).items()}
        out: dict[str, str | None] = {rel: h for rel, h in now.items() if self.manifest.get(rel) != h}
        out.update({rel: None for rel in self.manifest if rel not in now})
        return out

    def modified_files(self) -> set[str]:
        """Paths added, modified or deleted against the seed (all files when nothing was seeded)."""
        return set(self.changes())

    def export_diff(self, baseline_dir: Path | str | None = None) -> str:
        """Unified diff of this subtask's changes: baseline side from `baseline_dir` (default: the seed folder)."""
        base = Path(baseline_dir).resolve() if baseline_dir is not None else self.baseline
        return "".join(file_diff(rel, base, self.scratch_dir) for rel in sorted(self.changes()))


def _lines(p: Path | None) -> list[str]:
    if p is None or not p.is_file():
        return []
    return p.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)


def file_diff(rel: str, base: Path | None, new_root: Path | None) -> str:
    """One file's unified diff between `base/rel` and `new_root/rel`; a missing side is `/dev/null`."""
    old = base / rel if base is not None and (base / rel).is_file() else None
    new = new_root / rel if new_root is not None and (new_root / rel).is_file() else None
    return "".join(difflib.unified_diff(_lines(old), _lines(new), fromfile=f"a/{rel}" if old else "/dev/null",
                                        tofile=f"b/{rel}" if new else "/dev/null"))


def cleanup_scratchpads(root: Path | str | None = None, max_age_days: int = 7, *, base_dir: Path | str | None = None) -> int:
    """Purge run folders whose newest file or folder is older than `max_age_days`. Returns folders purged.
    `root` is the scratch root itself; `base_dir` (legacy, `services.py`) is the app home and maps to `scratch_root(base_dir)`."""
    if root is not None:
        scratch = Path(root)
    else:
        scratch = scratch_root(base_dir)
    if not scratch.exists():
        return 0
    cutoff = time.time() - max_age_days * 86400
    cleaned = 0
    for run_dir in list(scratch.iterdir()):
        if not run_dir.is_dir():
            continue
        try:
            newest = max([run_dir.stat().st_mtime, *(p.stat().st_mtime for p in run_dir.rglob("*"))])
        except OSError:
            continue
        if newest < cutoff:
            try:
                shutil.rmtree(run_dir)
                cleaned += 1
            except OSError:
                pass
    return cleaned

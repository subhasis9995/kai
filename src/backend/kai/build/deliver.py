"""The deliver phase (SPEC-build BD-7 / PBD-21): a written hand-over, no model run and nothing sent anywhere.

`run_hints` guesses how to start the project from the files it has; `render` writes `_bmad-output/DELIVERY.md`. Pushing to a remote is a
separate, explicit step (`BuildService.push`)."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

DELIVERY = "_bmad-output/DELIVERY.md"
REMOTE_OK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/@~+-]{0,299}$")        # a remote name or URL; never an option such as `--force`


def run_hints(ws: str | Path) -> list[str]:
    """Commands that probably install, test and start the project, read from its files; empty when nothing is recognised."""
    root, out = Path(ws), []
    pkg = root / "package.json"
    if pkg.is_file():
        try:
            scripts = (json.loads(pkg.read_text(encoding="utf8")) or {}).get("scripts") or {}
        except ValueError:
            scripts = {}
        out.append("npm install")
        out += [f"npm run {k}" if k != "test" else "npm test" for k in ("dev", "start", "test") if k in scripts][:3]
    if (root / "pyproject.toml").is_file() or (root / "requirements.txt").is_file():
        out.append("uv sync" if (root / "pyproject.toml").is_file() else "pip install -r requirements.txt")
        out.append("uv run pytest" if (root / "pyproject.toml").is_file() else "python -m pytest")
    if (root / "go.mod").is_file():
        out += ["go test ./...", "go run ."]
    if (root / "Cargo.toml").is_file():
        out += ["cargo test", "cargo run"]
    return out


def list_docs(ws: str | Path) -> list[str]:
    root = Path(ws) / "_bmad-output"
    if not root.is_dir():
        return []
    return [p.relative_to(root).as_posix() for p in sorted(root.rglob("*.md")) if p.is_file() and not any(x.startswith(".") for x in p.relative_to(root).parts) and p.name != "DELIVERY.md"]


def render(job: dict[str, Any], board: dict[str, Any] | None, branch: str, hints: list[str], docs: list[str]) -> str:
    stories = [f"- {c['ref']} {c['title']} ({col['title']})" for col in (board or {}).get("columns", []) for c in col["cards"]]
    lines = [
        f"# Delivery: {job['title']}", "",
        f"**Idea:** {job['idea'][:400]}", "",
        f"- Folder: `{job['workspace']}`",
        f"- Branch: `{branch or 'unknown'}`",
        f"- Stories: {(board or {}).get('done', 0)} of {(board or {}).get('total', 0)} done",
        f"- Spent: ${job['cost']:.2f}", "",
        "## How to run", "",
        *([f"    {h}" for h in hints] or ["No start command was recognised. Read the README or the architecture document."]), "",
        "## Stories", "", *(stories or ["None."]), "",
        "## Documents", "", *([f"- `{d}`" for d in docs] or ["None."]), "",
        "## Not done on purpose", "",
        "Nothing was pushed, deployed or published. To push the branch, approve it on the build page and name the remote.", "",
    ]
    return "\n".join(lines)

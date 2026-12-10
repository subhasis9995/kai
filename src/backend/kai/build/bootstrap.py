"""Workspace bootstrap for a build job (SPEC-build BD-3), with the workarounds found in the PBD-00 spike.

1. git repository (build-auto needs a clean tree and a branch per epic).
2. `npx bmad-method install` puts the skills in the project.
3. The `bmad setup` skill creates `_bmad/` (run through the injected `runner`, a `claude -p` call).
4. Setup leaves `tickets.py` and `frontmatter.py` where the skills do not look: copy them into place.
5. Prove it works with `tickets.py status`."""
from __future__ import annotations

import shutil
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from .. import aio
from ..errors import AppError
from . import prompts
from .standards import write_rules  # noqa: F401 - re-exported: bootstrap calls it, tests import it from here
from .tickets import SCRIPT, BoardError, read_board

Runner = Callable[..., Awaitable[Any]]
SKILL_SCRIPT_DIRS = (Path(".claude/skills/bmod-method/scripts"), Path(".claude/skills/bmad-agent-po/scripts"))
METHOD_SCRIPTS = Path("_bmad/method/scripts")
SHARED_SCRIPTS = Path("_bmad/scripts")


def fix_scripts(ws: Path) -> list[str]:
    """Copy BMAD's ticket scripts to where `bmad-build-auto` looks for them. Never overwrites; returns what it copied."""
    copied = []
    (ws / METHOD_SCRIPTS).mkdir(parents=True, exist_ok=True)
    for d in SKILL_SCRIPT_DIRS:
        for src in sorted((ws / d).glob("*.py")) if (ws / d).is_dir() else []:
            dst = ws / METHOD_SCRIPTS / src.name
            if not dst.exists():
                shutil.copy2(src, dst)
                copied.append(str(METHOD_SCRIPTS / src.name))
    fm = ws / METHOD_SCRIPTS / "frontmatter.py"
    if fm.exists() and (ws / SHARED_SCRIPTS).is_dir() and not (ws / SHARED_SCRIPTS / "frontmatter.py").exists():
        shutil.copy2(fm, ws / SHARED_SCRIPTS / "frontmatter.py")
        copied.append(str(SHARED_SCRIPTS / "frontmatter.py"))
    return copied


def _exe(name: str) -> str:
    return shutil.which(name) or name          # `npx` is `npx.cmd` on Windows


async def bootstrap_workspace(ws: str | Path, *, runner: Runner, run: Runner | None = None, probe: bool = True) -> None:
    """Idempotent: every step is skipped when its result is already there."""
    ws = Path(ws)
    run = run or aio.run_process
    ws.mkdir(parents=True, exist_ok=True)
    if not (ws / ".git").exists():
        await run([_exe("git"), "init"], cwd=str(ws), timeout=60, check=True)
    if not (ws / ".claude/skills/bmad").exists():
        await run([_exe("npx"), "--yes", "bmad-method", "install", "-m", "method", "-t", "claude-code", "-y"], cwd=str(ws), timeout=300, check=True)
    if not (ws / "_bmad/config.toml").exists():
        res = await runner(prompts.render("setup"), phase="setup", cwd=str(ws))
        if not res.ok:
            raise AppError(f"BMAD setup failed: {res.error[:300]}")
    fix_scripts(ws)
    write_rules(ws)
    if (ws / SCRIPT).exists() and probe:
        try:
            await read_board(ws, timeout_s=60)
        except BoardError as e:
            if "no active initiative" not in str(e):   # newer BMAD answers this before a job has an initiative: the script ran, which is all the probe proves
                raise
    elif not (ws / SCRIPT).exists():
        raise BoardError(f"BMAD setup did not produce {SCRIPT}")


async def commit_all(ws: str | Path, message: str, *, run: Runner | None = None) -> bool:
    """Commit everything (a clean tree is required before each story build). False when there was nothing to commit."""
    run = run or aio.run_process
    git = _exe("git")
    await run([git, "add", "-A"], cwd=str(ws), timeout=60, check=True)
    res = await run([git, "commit", "-m", message], cwd=str(ws), timeout=60)
    return res.returncode == 0


async def ensure_branch(ws: str | Path, name: str, *, run: Runner | None = None) -> None:
    run = run or aio.run_process
    git = _exe("git")
    cur = await run([git, "rev-parse", "--abbrev-ref", "HEAD"], cwd=str(ws), timeout=30)
    if cur.stdout.strip() == name:
        return
    res = await run([git, "checkout", name], cwd=str(ws), timeout=30)
    if res.returncode != 0:
        await run([git, "checkout", "-b", name], cwd=str(ws), timeout=30, check=True)


async def diff_signature(ws: str | Path, *, run: Runner | None = None) -> str:
    """What one build attempt left behind: the newest commit plus `git diff --stat HEAD`. Two attempts with the same signature got nowhere."""
    run = run or aio.run_process
    git = _exe("git")
    head = await run([git, "rev-parse", "HEAD"], cwd=str(ws), timeout=30)
    stat = await run([git, "diff", "--stat", "HEAD"], cwd=str(ws), timeout=30)
    return f"{head.stdout.strip()}\n{stat.stdout.strip()}".strip()


async def current_branch(ws: str | Path, *, run: Runner | None = None) -> str:
    run = run or aio.run_process
    res = await run([_exe("git"), "rev-parse", "--abbrev-ref", "HEAD"], cwd=str(ws), timeout=30)
    return res.stdout.strip() if res.returncode == 0 else ""


async def push_branch(ws: str | Path, remote: str, branch: str, *, run: Runner | None = None) -> str:
    """`git push -u <remote> <branch>`; only ever called after an explicit approval. Returns git's own output."""
    run = run or aio.run_process
    res = await run([_exe("git"), "push", "-u", remote, branch], cwd=str(ws), timeout=300)
    if res.returncode != 0:
        raise AppError(f"git push failed: {(res.stderr or res.stdout).strip()[:300]}")
    return (res.stderr or res.stdout).strip()[:500]

"""The real runner for build phases: one headless `claude -p` call (SPEC-build BD-2, BD-L4 / PBD-03b).

Flags and permissions are the ones that worked in the PBD-00 spike (docs/analysis/ANALYSIS-bmad-spike-2026-12-02.md): stdin prompt,
stream-json, `acceptEdits`, never `--dangerously-skip-permissions`, `--max-budget-usd` per run, `--add-dir` plus `Read(...)` rules for
the real skill folders (the skills are symlinks that resolve outside the project), and per-stack shell tools. No bare `Bash`, no web.
The folder must sit under `delegate.roots`, the global budgets are checked first, and every run lands in the usage ledger
(`feature="build"`, `ref=<job id>`). Cancel and idle timeout kill the whole process tree."""
from __future__ import annotations

import os
import shutil
from pathlib import Path
from types import SimpleNamespace

from .. import aio
from ..cli_prompt import claude_argv
from ..coder import DEFAULT_STACK, STACKS, detect_stack
from ..delegate import EDIT_TOOLS, Delegate, parse_line
from ..errors import AppError
from .service import RunResult

BASE_TOOLS = ["Bash(uv:*)", "Bash(python:*)", "Bash(pytest:*)", "Bash(git:*)"]
NEEDS = ("claude", "git", "uv", "npx")                  # the Claude CLI, version control, BMAD's scripts, BMAD's installer
TAIL_CAP = 4000


def read_rule(path: str | Path) -> str:
    """`Read(//c/Users/me/skills/**)`: the allow-rule form of an absolute path (drive letters become `//c/...`)."""
    p = Path(path).as_posix()
    if len(p) > 1 and p[1] == ":":
        p = "/" + p[0].lower() + p[2:]
    return f"Read(/{p}/**)"


class ClaudeRunner:
    def __init__(self, cfg, store, ledger=None, bus=None, budgets=None, run=None, idle_timeout: float = 300, skill_dirs: list | None = None):
        self.cfg, self.st, self.ledger, self.bus, self.budgets = cfg, store, ledger, bus, budgets
        self.run_cmd = run or _default_stream
        self.idle_timeout = idle_timeout
        self._skill_dirs = skill_dirs
        self._tail: dict[str, str] = {}

    def skill_dirs(self) -> list[str]:
        """Real folders (symlinks resolved) of the user-level skills, which the project's skill links point into."""
        cands = self._skill_dirs if self._skill_dirs is not None else [Path.home() / ".claude" / "skills", Path.home() / ".agents" / "skills"]
        out: list[str] = []
        for c in cands:
            real = os.path.realpath(str(c))
            if os.path.isdir(real) and real not in out:
                out.append(real)
        return out

    def _resolve(self, cwd: str) -> str:
        holder = SimpleNamespace(roots=lambda: list(self.st.get_setting("delegate.roots", []) or []))
        return Delegate.resolve_cwd(holder, cwd)           # same directory allowlist as the Claude Code delegate

    def _cmd(self, cwd: str, budget_usd: float, session_id: str = "") -> list[str]:
        model = str(self.st.get_setting("build.model", "") or self.cfg.claude_model)
        effort = str(self.st.get_setting("build.effort", "") or self.cfg.claude_effort)
        exe = shutil.which(self.cfg.claude_bin) or self.cfg.claude_bin
        cmd = claude_argv(exe, "--output-format", "stream-json", "--verbose", "--include-partial-messages", "--model", model, "--effort", effort,
                          "--max-budget-usd", str(float(budget_usd)), "--permission-mode", "acceptEdits")
        if session_id:
            cmd += ["--resume", session_id]
        dirs = self.skill_dirs()
        if dirs:
            cmd += ["--add-dir", *dirs]
        stack = STACKS.get(detect_stack(cwd), STACKS[DEFAULT_STACK])
        return [*cmd, "--allowedTools", *EDIT_TOOLS, *[read_rule(d) for d in dirs], *BASE_TOOLS, *stack]

    def tail(self, job_id: str) -> str:
        return self._tail.get(job_id, "")

    def missing(self) -> list[str]:
        return [n for n in NEEDS if not shutil.which(self.cfg.claude_bin if n == "claude" else n)]

    def probe(self) -> bool:
        return not self.missing()

    async def __call__(self, prompt: str, *, phase: str = "", cwd: str = "", budget_usd: float = 2.0, job_id: str = "", session_id: str = "") -> RunResult:
        try:
            real = self._resolve(cwd)
            if self.budgets is not None:
                self.budgets.check()
        except AppError as e:
            return RunResult(False, error=e.message or str(e))
        state: dict = {"accum": ""}

        def on_line(line):
            text = parse_line(line, state)
            if text and not state["_result_event"]:
                state["accum"] = (state["accum"] + text)[-TAIL_CAP:]
                if job_id:
                    self._tail[job_id] = state["accum"]
                if self.bus is not None:
                    self.bus.publish("build_output", {"job_id": job_id, "text": text})

        r = await self.run_cmd(self._cmd(real, budget_usd, session_id), idle_timeout=self.idle_timeout, on_line=on_line, cwd=real, input=prompt)
        sub = str(state.get("subtype", "")).lower()
        text = state.get("result_text") or state["accum"] or ""
        ok = r.returncode == 0 and not state.get("is_error") and "budget" not in sub
        cost = float(state.get("cost_usd", 0.0))
        if ok:
            error = ""
        elif "budget" in sub:
            error = f"The {phase or 'run'} hit its run budget of {budget_usd:g} USD."
        else:
            error = (r.stderr.strip()[:300] if r.returncode and not text else text.strip()[:300]) or "claude exited non-zero"
        await self._ledger(job_id, state, text, prompt, cost, ok)
        return RunResult(ok, cost, text, state.get("session_id", "") or "", error)

    async def _ledger(self, job_id: str, state: dict, text: str, prompt: str, cost: float, ok: bool) -> None:
        if self.ledger is None:
            return
        tokens, estimated = state.get("tokens"), False
        if not tokens:
            tokens, estimated = max(1, (len(prompt) + len(text)) // 4), True
        model = str(self.st.get_setting("build.model", "") or self.cfg.claude_model)
        await aio.run_blocking(lambda: self.ledger.record("claude", model, "build", int(tokens), 0, external=True, cost_usd=cost, ref=job_id,
                                                          feature="build", estimated=estimated, ok=ok))


async def _default_stream(cmd, *, idle_timeout, on_line, env=None, cwd=None, input=None):
    return await aio.stream_process_lines(cmd, idle_timeout=idle_timeout, on_line=on_line, env=env, cwd=cwd, input=input, kill_tree=True)

"""Coder: wraps claude / gemini CLIs headless. Budget-checked, branch-per-task, approval for risky prompts.

PC-25/C-H2: `Coder.run` is async, streaming `claude -p --output-format stream-json --include-partial-messages`
line by line over `aio.stream_process_lines`, publishing `coder_output` bus events as text arrives. The old flat
900s wall is gone; a silent child (no output for `idle_timeout` seconds, default 300) is what times out now. A
`timeout` constructor arg still exists but means something different: an OPTIONAL outer hard ceiling on the whole
call, on top of the idle timeout (default `None` = no outer ceiling - the idle timeout alone gates a run).

PC-26/C-H3: the stream's `session_id` (best-effort parsed - see `_parse_claude_line`) is persisted on
`task.coder_session` and replayed via `--resume` on the task's next step, so a multi-step build stays one
conversation.

PC-27/C-H4: `STACKS` replaces the old hardcoded `--allowedTools` list with per-stack profiles, chosen by
`detect_stack` (workspace contents) or a task's declared stack.
"""
import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
from pathlib import Path

from pydantic import BaseModel

from . import aio
from .cli_prompt import claude_argv, gemini_argv
from .config import Config
from .store import Store, ensure_column
from .task_standards import enforce as enforce_standards
from .tools_registry import Done, Risk, Tool
from .workspace import deleted_files, ensure_workspace, finish_task, prepare_task_branch

log = logging.getLogger("kai.coder")

RISKY = re.compile(
    r"(push\s+(--force|-f)\b|rm\s+-rf|\bdelete\b|\bdrop\s+(table|database)\b|\bdeploy\b|--no-verify|reset\s+--hard)",
    re.I)

# PC-27/C-H4: per-stack `--allowedTools` profiles. String shape (`Bash(<tool>:*)`) mirrors the CLI's own
# allowlist syntax, generalised from the previous hardcoded pytest/npm/npx/node list.
STACKS: dict[str, list[str]] = {
    "android": ["Bash(gradle:*)", "Bash(gradlew:*)", "Bash(java:*)", "Bash(sdkmanager:*)", "Bash(adb:*)"],
    "web": ["Bash(npm:*)", "Bash(npx:*)", "Bash(node:*)", "Bash(vite:*)"],
    "python": ["Bash(uv:*)", "Bash(pip:*)", "Bash(python -m pytest:*)", "Bash(.venv/Scripts/python -m pytest:*)"],
    "node": ["Bash(npm:*)", "Bash(npx:*)", "Bash(node:*)"],
}
DEFAULT_STACK = "python"  # this repo's own primary stack; also the fallback when nothing else matches


def detect_stack(repo, declared: str | None = None) -> str:
    """Workspace-content detection (C-H4), in the spec's own precedence order (android > web > python), with one
    documented judgment call: a bare `package.json` is ambiguous between a plain Node script and a full web/vite
    app, and the spec says the declared task stack is the actual disambiguator - so `package.json` alone resolves
    to "node" (the narrower, safer toolset) unless the task explicitly declares `stack="web"`."""
    repo = Path(repo)
    if (repo / "build.gradle").exists() or (repo / "build.gradle.kts").exists():
        return "android"
    if (repo / "package.json").exists():
        return "web" if declared == "web" else "node"
    if (repo / "pyproject.toml").exists():
        return "python"
    return declared if declared in STACKS else DEFAULT_STACK


class NeedsApproval(Exception):
    """A risky prompt (or, for the C-H6 deletion guard, an unexpected file deletion) pending human approval.
    Mirrors the existing `approval` table flow (`Approvals.pending()`/`.decide()`) rather than inventing a second
    one - see `code_task`'s deletion guard below for why this exception is reused for that too."""


def check_risky(text: str) -> bool:
    return bool(RISKY.search(text))


def _git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)  # noqa: TID251 - sync git helper


async def _default_stream(cmd, *, idle_timeout, on_line, env=None, cwd=None, input=None):
    return await aio.stream_process_lines(cmd, idle_timeout=idle_timeout, on_line=on_line, env=env, cwd=cwd, input=input)


def _extract_delta_text(ev: dict) -> str | None:
    """Best-effort text delta extraction from one `--include-partial-messages` stream-json event.

    ASSUMPTION (medium confidence, not verified against a live `claude` binary): `--include-partial-messages`
    wraps the raw Anthropic Messages-API streaming events (the same shape used by the SDK's own streaming
    responses) inside `{"type": "stream_event", "event": {...}}`. A `content_block_delta` event with a
    `text_delta` carries `event.delta.text`. Several other plausible shapes are also probed defensively so an
    unexpected but still-JSON line degrades to "no delta text found" instead of crashing the run."""
    if ev.get("type") == "stream_event":
        inner = ev.get("event") or {}
        delta = inner.get("delta") or {}
        if isinstance(delta.get("text"), str):
            return delta["text"]
        if isinstance(inner.get("text"), str):
            return inner["text"]
    delta = ev.get("delta")
    if isinstance(delta, dict) and isinstance(delta.get("text"), str):
        return delta["text"]
    return None


class Coder:
    def __init__(self, cfg: Config, store: Store, run=None, git=_git, per_task_budget=200_000,
                 idle_timeout=300, timeout=None, monthly_budget=None, bus=None):
        ensure_column(store.conn, "task", "coder_session", "text")  # PC-26/C-H3
        self.cfg, self.store, self.run_cmd, self.git = cfg, store, run or _default_stream, git
        self.per_task_budget, self.idle_timeout, self.timeout = per_task_budget, idle_timeout, timeout
        self.monthly_budget, self.bus = monthly_budget, bus

    def _cmd(self, backend, prompt=None, stack=DEFAULT_STACK, session_id=None):
        if backend == "claude":
            exe = shutil.which(self.cfg.claude_bin) or self.cfg.claude_bin
            allowed = STACKS.get(stack, STACKS[DEFAULT_STACK])
            cmd = claude_argv(
                exe,
                "--output-format", "stream-json", "--verbose", "--include-partial-messages",
                "--permission-mode", "acceptEdits",
                "--model", self.cfg.claude_model, "--effort", self.cfg.claude_effort,
                "--allowedTools", *allowed,
            )
            # C-H6: --dangerously-skip-permissions must never appear on this command line.
            if session_id:
                cmd += ["--resume", session_id]
            return cmd
        exe = shutil.which(self.cfg.gemini_bin) or self.cfg.gemini_bin
        return gemini_argv(exe, "--approval-mode", "auto_edit")

    def _get_session(self, task_id) -> str | None:
        row = self.store.get_task(task_id)
        return (row or {}).get("coder_session") or None

    def _save_session(self, task_id, session_id):
        with self.store.conn:
            self.store.conn.execute("update task set coder_session=? where id=?", (session_id, task_id))

    def _parse_claude_line(self, line: str, state: dict) -> str | None:
        """One stream-json line -> incremental text (if any), updating `state` in place with session id / final
        result / usage. Unparsable lines are skipped, not fatal (PC-25: the CLI's own format is not ours to trust
        blindly - a stray non-JSON line, e.g. a stderr-ish banner on stdout, must not kill the whole run)."""
        line = line.strip()
        if not line:
            return None
        try:
            ev = json.loads(line)
        except ValueError:
            log.debug("coder: unparsable stream-json line, skipped: %.200s", line)
            return None
        if not isinstance(ev, dict):
            return None
        # ASSUMPTION (medium confidence): both the initial `system`/`init` event and the final `result` event
        # carry the conversation's `session_id` at the top level; `--resume` takes that same value.
        sid = ev.get("session_id") or ev.get("sessionId")
        if sid:
            state["session_id"] = sid
        etype = ev.get("type")
        if etype == "result":
            state["result_text"] = ev.get("result") or state.get("result_text")
            u = ev.get("usage") or {}
            if u:
                state["tokens"] = u.get("input_tokens", 0) + u.get("output_tokens", 0)
            return state["result_text"] if state["result_text"] else None
        return _extract_delta_text(ev)

    def _parse_gemini_line(self, line: str, state: dict) -> str | None:
        return line if line else None

    @aio.dual
    async def run(self, task_id, prompt, repo, backend=None, approved=False, use_branch=True, stack=None):
        backend = backend or self.cfg.coder_backend
        if check_risky(prompt) and not approved:
            with self.store.conn:
                self.store.conn.execute("insert into approval(kind,ref,status) values('action',?, 'pending')",
                                        (f"task:{task_id}:{prompt[:200]}",))
            raise NeedsApproval(prompt)
        self.store.check_budget(task_id, self.per_task_budget)
        if self.monthly_budget:
            self.store.check_monthly_budget(self.monthly_budget)
        if use_branch:
            await aio.run_blocking(self.git, repo, "switch", "-C", f"task/{task_id}")
        # C-H4: `stack` is threaded through explicitly (the "declared" stack, e.g. from `code_task`'s own arg)
        # rather than a new task-table column - if the caller already knows the stack, detection is skipped
        # entirely; otherwise it falls back to reading the workspace contents.
        stack = stack or detect_stack(repo)
        session_id = self._get_session(task_id) if backend == "claude" else None
        cmd = self._cmd(backend, prompt, stack=stack, session_id=session_id)
        env = None
        if backend == "gemini" and self.cfg.google_api_key:
            env = {**os.environ, "GEMINI_API_KEY": self.cfg.google_api_key}

        state: dict = {"accum": "", "raw": "", "tokens": 0, "session_id": session_id, "result_text": None}
        parse_line = self._parse_claude_line if backend == "claude" else self._parse_gemini_line

        def on_line(line):
            state["raw"] += line  # raw fallback for error reporting even when a line fails to parse
            text = parse_line(line, state)
            if text:
                state["accum"] += text
                if self.bus is not None:
                    self.bus.publish("coder_output", {"type": "coder_output", "task_id": task_id, "text": text})

        call = self.run_cmd(cmd, idle_timeout=self.idle_timeout, on_line=on_line, env=env, cwd=repo, input=prompt)
        r = await asyncio.wait_for(call, self.timeout) if self.timeout else await call
        if r.returncode != 0:
            raise RuntimeError((state["result_text"] or state["accum"] or state["raw"] or r.stderr).strip()[:300])
        text = state["result_text"] or state["accum"] or ""
        tokens = state["tokens"] or (len(text) + len(prompt)) // 4
        new_session = state.get("session_id")
        if new_session and new_session != session_id:
            self._save_session(task_id, new_session)
        self.store.add_tokens(task_id, tokens)
        self.store.add_trace(task_id, "coder", action=f"{backend}: {prompt[:200]}", observation=text[:2000])
        return text


class CodeTaskArgs(BaseModel):
    task_id: int
    prompt: str
    stack: str | None = None
    backend: str | None = None


def register_coder_tools(reg, coder: Coder, store: Store, cfg: Config) -> list[str]:
    """PC-28/C-H5+C-H6: `code_task` as a policed tool, mirroring `video.py`'s explicit-registration style (its
    args - `task_id`/`prompt`/optional `stack`/`backend` - don't fit `hands.py`'s bare-function-signature
    auto-derivation).

    Workspace resolution: the tool resolves `repo` itself from `task_id`, mirroring `__main__.py`'s own
    `ws_of = lambda tid: ensure_workspace(st.task_workspace(tid))`, so a chat/routine caller only ever needs a
    task id and a prompt - not a workspace path.

    Branch lifecycle: `prepare_task_branch` runs BEFORE the coder call (clean `task/<id>` branch off `master`,
    committing any leftovers first); `Coder.run` is called with `use_branch=False` so it does not also try to
    switch/create the branch itself. `finish_task` (commit) runs AFTER, but only once the deletion guard below is
    clean. This handler calling `finish_task` itself (rather than relying on `__main__.py`'s orchestrator
    on_finish hook) is deliberate: `code_task` is a NEW entry point reachable from chat/routines directly through
    the ToolRegistry, a different call path from the orchestrator's own step loop, so nothing else will commit
    this branch if this handler doesn't.

    Deletion guard (C-H6): `workspace.deleted_files` runs on the still-uncommitted working tree before
    `finish_task` ever touches it. A hit means a file that already existed on `master` is now gone - which no
    legitimate "add a feature" prompt should do - so the branch is deliberately left UNCOMMITTED (nothing lost
    either way) and escalated by inserting an `approval` row + raising `NeedsApproval`, reusing the exact
    mechanism `Coder.run` already uses for `check_risky` prompts, rather than inventing a second review channel
    next to `Executor`'s own `Reviews`/`ExecResult` "review" status (that one is for the POLICY ENGINE deciding
    BEFORE a call runs; this is a tool escalating from its OWN inspection AFTER running, which nothing else in
    this codebase does yet - see the module docstring on `NeedsApproval`). `Executor._run` catches the exception
    like any other handler fault (records a `fail` receipt/audit entry, returns `ExecResult(status="error",
    error_code="INTERNAL")`); the `approval` row is what actually carries the "a human must look at this" signal
    forward - through the existing `Approvals.pending()/.decide()` path already used by the CLI/API today.
    """
    def probe() -> bool:
        binname = cfg.claude_bin if cfg.coder_backend == "claude" else cfg.gemini_bin
        return bool(shutil.which(binname))

    async def code_task(task_id: int, prompt: str, stack: str | None = None, backend: str | None = None):
        repo = ensure_workspace(store.task_workspace(task_id))
        await aio.run_blocking(prepare_task_branch, repo, task_id)
        text = await coder.run(task_id, prompt, repo, backend=backend, use_branch=False, stack=stack)
        await enforce_standards(lambda p: coder.run(task_id, p, repo, backend=backend, use_branch=False, stack=stack),
                                lambda a, o: store.add_trace(task_id, "standards", action=a, observation=o), repo)
        deleted = await aio.run_blocking(deleted_files, repo)
        if deleted:
            with store.conn:
                store.conn.execute(
                    "insert into approval(kind,ref,status) values('action',?, 'pending')",
                    (f"task:{task_id}:deleted:{','.join(deleted)[:180]}",))
            raise NeedsApproval(f"task {task_id} deleted pre-existing files: {', '.join(deleted)}")
        await aio.run_blocking(finish_task, repo, task_id)
        return Done(text, None)

    tool = Tool("code_task", "Run a coding task through the configured coder CLI (Claude/Gemini) on the task's "
                "own git branch, committing the result on success. Deletions of pre-existing files escalate for "
                "human review instead of being committed.", CodeTaskArgs, Risk.WRITE_LOCAL, code_task,
                timeout_s=0)   # AG-9: a coder CLI run takes minutes; it has its own CLI timeout
    registered = reg.register(tool, replace=True, probe=probe)
    return [registered.name] if registered is not None else []

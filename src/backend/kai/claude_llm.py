"""Claude as the thinking model (planner / reviewer / reflector) + composite router with local model.

Local model = router/orchestrator only (D10): it only handles 'summary' (formatting the user reply).
"""
import json
import logging
import re
import shutil
import subprocess

from . import aio, prompts
from .cli_prompt import claude_argv
from .config import Config
from .errors import AppError, ProviderDown, Timeout
from .llm import aw, system_for

log = logging.getLogger("kai.claude")

SYSTEM = {k: prompts.load("claude." + k) for k in ("plan", "review", "reflect", "ingest", "summary")}

HEAVY_KINDS = {"plan", "review", "reflect", "ingest", "skill_author", "skill_review", "team_plan", "team_draft", "team_review"}


async def _run(cmd, timeout, env=None, cwd=None, input=None):  # noqa: ASYNC109 - forwarded to the transport, not a manual deadline
    """Headless CLI call without blocking the loop; kills the child on timeout/cancellation (aio.run_process)."""
    return await aio.run_process(cmd, timeout=timeout, env=env, cwd=cwd, input=input)


_SIGN_IN = re.compile(r"authenticat|oauth|log ?in|sign ?in|session expired|credential|unauthori[sz]ed|401", re.I)


def _cli_failure(stdout: str, stderr: str) -> tuple[str, str] | None:
    """(message, hint) when the CLI printed its JSON with `is_error` true - exit code 0 or not. The CLI's own `result` text is the
    reason (e.g. "Failed to authenticate: OAuth session expired"); a sign-in problem says how to fix it. None for anything else."""
    try:
        data = json.loads((stdout or "").strip())
    except ValueError:
        return None
    if not (isinstance(data, dict) and data.get("is_error")):
        return None
    msg = str(data.get("result") or "").strip() or "Claude Code returned an error"
    hint = "Sign in again: run `claude` in a terminal, complete the login, then retry." if _SIGN_IN.search(msg) else ""
    return f"Claude Code: {msg[:300]}", hint



_EFFORT_ORDER = ("low", "medium", "high", "xhigh", "max")
# PR-05: long-form writing where depth is the product. The configured effort is a floor for everything else, never lowered here.
EFFORT_FLOOR = {"study_lesson": "medium", "study_research": "medium", "study_entity": "medium", "study_curriculum": "medium",
                "research_section": "medium", "research_summary": "medium", "research_notes": "medium", "research_plan": "medium"}


def effort_for(kind: str, configured: str) -> str:
    """The effort for one call: the configured one, raised to the kind's floor when the floor is higher."""
    floor = EFFORT_FLOOR.get(kind, "")
    if configured not in _EFFORT_ORDER or floor not in _EFFORT_ORDER:
        return configured
    return floor if _EFFORT_ORDER.index(floor) > _EFFORT_ORDER.index(configured) else configured

class ClaudeLLM:
    """llm(kind, prompt) -> text via headless Claude Code. Records last_tokens for accounting."""

    def __init__(self, cfg: Config, run=_run, timeout=300, cwd=None):
        self.cfg, self.run, self.timeout, self.cwd, self.last_tokens = cfg, run, timeout, cwd, 0
        self.last_usage = {}

    def _system(self, kind):
        if kind in SYSTEM:
            return SYSTEM[kind]
        try:
            return prompts.load("claude." + kind)
        except KeyError:
            return system_for(kind)

    @aio.dual
    async def ask_usage(self, kind: str, prompt: str, *, image_dir=None) -> tuple[str, dict]:
        """Run the Claude CLI. Raises Timeout (retryable) on deadline, ProviderDown on failure; cancel kills the child.
        `image_dir` (BF-V1): a folder holding the image(s) the prompt names; the CLI may then use ONLY its Read tool, inside that
        folder, so it can look at a screenshot. Without it the call is text-only (no tools)."""
        exe = shutil.which(self.cfg.claude_bin) or self.cfg.claude_bin
        full = f"{self._system(kind)}\n\n{prompt}"
        cmd = claude_argv(
            exe,
            "--output-format", "json",
            "--model", self.cfg.claude_model,
            "--effort", effort_for(kind, self.cfg.claude_effort),
            *(("--tools", "Read", "--allowedTools", "Read") if image_dir else ("--tools", "")),
            # text-only call: skip MCP servers, skills, session files and user settings (cuts ~40k tokens of context)
            "--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence", "--setting-sources", "",
        )
        try:
            try:
                r = await aw(self.run(cmd, self.timeout, cwd=image_dir or self.cwd, input=full))
            except TypeError:
                r = await aw(self.run(cmd, self.timeout, cwd=image_dir or self.cwd))
        except Timeout:
            raise
        except subprocess.TimeoutExpired as ex:
            raise Timeout(f"claude timed out after {self.timeout}s", cause=ex) from ex
        except AppError as ex:
            raise ProviderDown(f"claude could not run: {ex.message}", retryable=False, cause=ex) from ex
        failure = _cli_failure(r.stdout, r.stderr)
        if r.returncode != 0 or failure:
            msg, hint = failure or ((r.stdout or r.stderr).strip()[:300] or "claude exited non-zero", "")
            raise ProviderDown(msg, hint)
        text = r.stdout
        tin, tout, cost, est = len(full) // 4, max(1, len(r.stdout) // 4), 0.0, True
        try:
            data = json.loads(r.stdout)
            text = data.get("result", text)
            u = data.get("usage") or {}
            if u:
                tin = (u.get("input_tokens", 0) + u.get("cache_creation_input_tokens", 0)
                       + u.get("cache_read_input_tokens", 0))
                tout, est = u.get("output_tokens", 0), False
            cost = float(data.get("total_cost_usd") or 0)
            if not u:
                tout = max(1, len(text) // 4)
        except (ValueError, AttributeError, TypeError):
            log.debug("claude reply was not JSON; using estimates")
        usage = {"in": tin, "out": tout, "cost": cost, "estimated": est, "model": self.cfg.claude_model}
        return text.strip(), usage

    @aio.dual
    async def __call__(self, kind: str, prompt: str) -> str:
        text, u = await aw(self.ask_usage(kind, prompt))
        self.last_usage = u
        self.last_tokens = u["in"] + u["out"]
        return text


class CompositeLLM:
    def __init__(self, heavy, soft):
        self.heavy, self.soft = heavy, soft
        self.last_tokens = 0
        self.last_usage = {}

    @aio.dual
    async def ask_usage(self, kind: str, prompt: str) -> tuple[str, dict]:
        if kind in HEAVY_KINDS:
            if hasattr(self.heavy, "ask_usage"):
                text, u = await aw(self.heavy.ask_usage(kind, prompt))
                self.last_usage = u
                self.last_tokens = u.get("in", 0) + u.get("out", 0)
                return text, u
            text = await aw(self.heavy(kind, prompt))
            u = getattr(self.heavy, "last_usage", {})
            self.last_usage = u
            self.last_tokens = getattr(self.heavy, "last_tokens", 0)
            return text, u
        try:
            if hasattr(self.soft, "ask_usage"):
                text, u = await aw(self.soft.ask_usage(kind, prompt))
                self.last_usage = u
                self.last_tokens = u.get("in", 0) + u.get("out", 0)
                return text, u
            text = await aw(self.soft(kind, prompt))
            self.last_usage = getattr(self.soft, "last_usage", {})
            self.last_tokens = 0
            return text, self.last_usage
        except Exception:  # noqa: BLE001 - local model down: Claude covers (CancelledError still propagates)
            if hasattr(self.heavy, "ask_usage"):
                text, u = await aw(self.heavy.ask_usage(kind, prompt))
                self.last_usage = u
                self.last_tokens = u.get("in", 0) + u.get("out", 0)
                return text, u
            text = await aw(self.heavy(kind, prompt))
            u = getattr(self.heavy, "last_usage", {})
            self.last_usage = u
            self.last_tokens = getattr(self.heavy, "last_tokens", 0)
            return text, u

    @aio.dual
    async def __call__(self, kind, prompt):
        text, u = await aw(self.ask_usage(kind, prompt))
        self.last_usage = u
        self.last_tokens = u.get("in", 0) + u.get("out", 0)
        return text

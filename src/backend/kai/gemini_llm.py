"""Gemini as the H2 tier (vision / image / grounded search / H1 failover) - twin of claude_llm.ClaudeLLM.

Local model = router/orchestrator only (D10). Claude (H1) = planner/reviewer/reflector. Gemini (H2) covers
modalities Claude cannot do at all (vision, image generation) and stands in when Claude is down (ADR-008 D1).
"""
import json
import logging
import shutil
import subprocess

from . import aio, prompts
from .cli_prompt import gemini_argv
from .config import Config
from .errors import AppError, ProviderDown, Timeout
from .llm import aw

log = logging.getLogger("kai.gemini")

# No dedicated gemini.* prompt files exist yet (see prompts/*.md): preload what's there, fall back to plain
# kind-named prompts (shared with Claude, e.g. "plan"/"review") and finally to no system prompt at all rather
# than crashing __call__ over a missing prompt file.
SYSTEM = {}
for _k in ("vision", "image"):
    try:
        SYSTEM[_k] = prompts.load("gemini." + _k)
    except KeyError:
        pass


async def _run(cmd, timeout, env=None, cwd=None, input=None):  # noqa: ASYNC109 - forwarded to the transport, not a manual deadline
    """Headless CLI call without blocking the loop; kills the child on timeout/cancellation (aio.run_process)."""
    return await aio.run_process(cmd, timeout=timeout, env=env, cwd=cwd, input=input)


class GeminiLLM:
    """llm(kind, prompt) -> text via headless Gemini CLI. Records last_tokens for accounting.

    Twin of ClaudeLLM: same call/usage/error-mapping contract, different CLI binary. The real `gemini` CLI was
    not available on this machine to verify beyond `-p`/`--output-format json` (both documented Gemini CLI
    flags); no `--model`/`--effort` equivalent is sent because no such config exists yet and Gemini's actual
    flags for that may not mirror Claude's - add them once verified rather than guessed.
    """

    def __init__(self, cfg: Config, run=_run, timeout=300, cwd=None):
        self.cfg, self.run, self.timeout, self.cwd, self.last_tokens = cfg, run, timeout, cwd, 0
        self.last_usage = {}

    def _system(self, kind):
        if kind in SYSTEM:
            return SYSTEM[kind]
        try:
            return prompts.load("gemini." + kind)
        except KeyError:
            pass
        try:
            return prompts.load(kind)
        except KeyError:
            return ""

    @aio.dual
    async def ask_usage(self, kind: str, prompt: str) -> tuple[str, dict]:
        """Run the Gemini CLI. Raises Timeout (retryable) on deadline, ProviderDown on failure; cancel kills the child."""
        exe = shutil.which(self.cfg.gemini_bin) or self.cfg.gemini_bin
        sys = self._system(kind)
        full = f"{sys}\n\n{prompt}" if sys else prompt
        cmd = gemini_argv(exe, "--output-format", "json")
        try:
            r = await aw(self.run(cmd, self.timeout, cwd=self.cwd, input=full))
        except Timeout:
            raise
        except subprocess.TimeoutExpired as ex:
            raise Timeout(f"gemini timed out after {self.timeout}s", cause=ex) from ex
        except AppError as ex:
            raise ProviderDown(f"gemini could not run: {ex.message}", retryable=False, cause=ex) from ex
        if r.returncode != 0:
            raise ProviderDown((r.stdout or r.stderr).strip()[:300] or "gemini exited non-zero")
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
            log.debug("gemini reply was not JSON; using estimates")
        usage = {"in": tin, "out": tout, "cost": cost, "estimated": est, "model": "gemini"}
        return text.strip(), usage

    @aio.dual
    async def __call__(self, kind: str, prompt: str) -> str:
        text, u = await aw(self.ask_usage(kind, prompt))
        self.last_usage = u
        self.last_tokens = u["in"] + u["out"]
        return text

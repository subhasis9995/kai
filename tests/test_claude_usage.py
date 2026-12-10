import json

from kai import aio
from kai.claude_llm import ClaudeLLM
from kai.config import Config


class Fake:
    def __init__(self, out, rc=0):
        self.out, self.rc = out, rc

    async def __call__(self, cmd, timeout, env=None, cwd=None):
        return aio.ProcResult(self.rc, self.out, "")


async def test_real_usage_and_cost_parsed_including_cache_tokens():
    out = json.dumps({"result": "ok", "total_cost_usd": 0.0123,
                      "usage": {"input_tokens": 10, "cache_creation_input_tokens": 5,
                                "cache_read_input_tokens": 100, "output_tokens": 7}})
    c = ClaudeLLM(Config(), run=Fake(out))
    assert await c("plan", "x") == "ok"
    assert c.last_usage == {"in": 115, "out": 7, "cost": 0.0123, "estimated": False, "model": "claude-sonnet-5"}
    assert c.last_tokens == 122


async def test_estimate_flagged_when_no_usage():
    c = ClaudeLLM(Config(), run=Fake("y" * 80))
    await c("plan", "p" * 40)
    assert c.last_usage["estimated"] is True and c.last_usage["in"] > 0 and c.last_usage["out"] == 20


async def test_any_prompt_file_kind_is_accepted():
    out = json.dumps({"result": "ok", "usage": {"input_tokens": 1, "output_tokens": 1}})
    c = ClaudeLLM(Config(), run=Fake(out))
    assert await c("chat", "hello") == "ok"  # falls back to prompts/chat.md


async def test_lean_context_flags_present():
    seen = []

    async def run(cmd, timeout, env=None, cwd=None):
        seen.append(cmd)
        return aio.ProcResult(0, json.dumps({"result": "ok", "usage": {"input_tokens": 1, "output_tokens": 1}}), "")

    await ClaudeLLM(Config(), run=run)("plan", "x")
    for flag in ("--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence"):
        assert flag in seen[0]
    assert seen[0][seen[0].index("--setting-sources") + 1] == ""

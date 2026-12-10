import asyncio
import json

import httpx
import pytest

from kai.model_test import recommend_for_role, run_model_test
from kai.providers import OllamaProvider, OpenAICompatProvider, ProviderError


class FakeProv:
    id = "ollama"

    def __init__(self, caps=("completion", "tools"), replies=None, tps=(80, 1.0), tool_call=True, fail_on=None):
        self.caps, self.tps, self.tool_call, self.fail_on = list(caps), tps, tool_call, fail_on
        self.replies = replies or {}
        self.calls = []

    async def show(self, model):
        return {"capabilities": self.caps, "details": {}, "context_length": 8192}

    async def chat_raw(self, model, messages, options=None, tools=None):
        self.calls.append((messages, options, tools))
        user = messages[-1]["content"]
        if self.fail_on and self.fail_on in user:
            raise ProviderError("model crashed")
        if tools:
            msg = {"content": "", "tool_calls": [{"function": {"name": "get_weather", "arguments": {"city": "Paris"}}}]} if self.tool_call \
                else {"content": "It is sunny."}
        elif "pong" in user:
            msg = {"content": self.replies.get("pong", "pong")}
        elif "JSON" in user or "json" in messages[0]["content"].lower():
            msg = {"content": self.replies.get("json", '{"ok": true, "n": 3}')}
        else:
            msg = {"content": "1, 2, 3"}
        n, secs = self.tps
        return {"message": msg, "eval_count": int(n * secs), "eval_duration": int(secs * 1e9)}


async def test_full_pass_on_a_good_model():
    r = await run_model_test(FakeProv(), "qwen3:4b-instruct")
    assert r["ok"] is True
    assert r["tokens_per_s"] == 80.0
    assert r["json_ok"] is True and r["clean_output"] is True and r["tool_calling"] == "yes"
    assert r["warnings"] == [] and "good" in r["summary"].lower()


async def test_tool_calling_not_attempted_without_capability():
    p = FakeProv(caps=("completion",))
    r = await run_model_test(p, "gemma3:12b")
    assert r["tool_calling"] == "n/a"
    assert all(c[2] is None for c in p.calls)


async def test_capable_model_that_never_calls_tools_is_flagged():
    r = await run_model_test(FakeProv(tool_call=False), "m")
    assert r["tool_calling"] == "no" and any("tool" in w.lower() for w in r["warnings"])


async def test_reasoning_leak_detected_by_verbose_answer_and_think_tags():
    leak = "Okay, the user wants me to reply with exactly one word: pong. Let me think about this carefully first."
    r = await run_model_test(FakeProv(replies={"pong": leak}), "qwen3:4b")
    assert r["clean_output"] is False and any("reasoning" in w.lower() for w in r["warnings"])
    r2 = await run_model_test(FakeProv(replies={"pong": "<think>hmm</think>pong"}), "m")
    assert r2["clean_output"] is False


async def test_json_failure_is_flagged():
    r = await run_model_test(FakeProv(replies={"json": "Sure! Here is the JSON you asked for."}), "m")
    assert r["json_ok"] is False and any("json" in w.lower() for w in r["warnings"])


async def test_json_in_code_fence_still_counts():
    r = await run_model_test(FakeProv(replies={"json": '```json\n{"ok": true, "n": 3}\n```'}), "m")
    assert r["json_ok"] is True


async def test_slow_model_is_flagged():
    r = await run_model_test(FakeProv(tps=(4, 1.0)), "big")
    assert r["tokens_per_s"] == 4.0 and any("slow" in w.lower() for w in r["warnings"])


async def test_provider_error_becomes_failed_result_not_exception():
    r = await run_model_test(FakeProv(fail_on="Count"), "m")
    assert r["ok"] is False and "crashed" in r["error"]


async def test_speed_from_wall_clock_when_provider_has_no_timings():
    class NoTiming(FakeProv):
        async def chat_raw(self, model, messages, options=None, tools=None):
            raw = await super().chat_raw(model, messages, options, tools)
            return {"message": raw["message"], "usage": {"completion_tokens": 40}}
    ticks = iter([0.0, 2.0] + [0.0, 0.1] * 10)
    r = await run_model_test(NoTiming(), "m", clock=lambda: next(ticks))
    assert r["tokens_per_s"] == 20.0


# ------------------------------------------------- provider tool passthrough
async def test_ollama_chat_raw_sends_tools():
    seen = {}

    def h(req):
        seen.update(json.loads(req.content))
        return httpx.Response(200, json={"message": {"content": ""}})
    p = OllamaProvider("http://o", client=httpx.AsyncClient(transport=httpx.MockTransport(h)))
    await p.chat_raw("m", [], tools=[{"type": "function", "function": {"name": "f"}}])
    assert seen["tools"][0]["function"]["name"] == "f"


async def test_openai_chat_raw_sends_tools():
    seen = {}

    def h(req):
        seen.update(json.loads(req.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": "x"}}]})
    p = OpenAICompatProvider("s", "http://h/v1", client=httpx.AsyncClient(transport=httpx.MockTransport(h)))
    await p.chat_raw("m", [], tools=[{"type": "function", "function": {"name": "f"}}])
    assert seen["tools"][0]["function"]["name"] == "f"


# ---------------------------------------------------------------- recommendation
def inst(name, gb, verdict="gpu", pct=100, caps=(), kind="chat"):
    return {"name": name, "size_bytes": int(gb * 1e9), "capabilities": list(caps),
            "fit": {"verdict": verdict, "gpu_pct": pct}}


MACHINE = [inst("qwen3:4b-instruct", 2.5, caps=("completion", "tools")),
           inst("qwen3:4b", 2.5, caps=("completion", "tools", "thinking")),
           inst("gemma4:12b", 7.6, "partial", 51, ("completion", "tools", "thinking", "vision")),
           inst("qwen3:14b", 9.3, "partial", 42, ("completion", "tools", "thinking")),
           inst("nomic-embed-text:latest", 0.27, caps=("embedding",))]


def test_recommend_chat_roles_prefers_fully_gpu_non_thinking():
    for role in ("router", "chat", "search", "summary", "soft_step", "task_qa"):
        rec = recommend_for_role(role, MACHINE)
        assert rec["model"] == "qwen3:4b-instruct", role
    assert "GPU" in recommend_for_role("router", MACHINE)["reason"]


def test_recommend_embeddings_picks_embedding_model_only():
    assert recommend_for_role("embeddings", MACHINE)["model"] == "nomic-embed-text:latest"
    assert recommend_for_role("embeddings", MACHINE[:4]) is None


def test_chat_roles_never_recommend_embedding_models():
    only_embed = [inst("nomic-embed-text:latest", 0.27, caps=("embedding",))]
    assert recommend_for_role("chat", only_embed) is None


def test_prefers_larger_model_when_both_fit_and_are_non_thinking():
    ms = [inst("llama3.2:3b", 2.0), inst("llama3.1:8b", 4.9)]
    assert recommend_for_role("chat", ms)["model"] == "llama3.1:8b"


def test_thinking_model_used_only_if_nothing_better_and_noted():
    ms = [inst("qwen3:4b", 2.5, caps=("thinking",)), inst("qwen3:14b", 9.3, "partial", 42, ("thinking",))]
    rec = recommend_for_role("chat", ms)
    assert rec["model"] == "qwen3:4b" and "thinking" in rec["reason"].lower()


def test_falls_back_to_best_partial_when_nothing_fits_gpu():
    ms = [inst("qwen3:14b", 9.3, "partial", 42), inst("gemma4:12b", 7.6, "partial", 51)]
    assert recommend_for_role("chat", ms)["model"] == "gemma4:12b"


def test_no_models_no_recommendation():
    assert recommend_for_role("chat", []) is None


def test_instruct_variant_beats_thinking_base_even_when_ollama_flags_both_as_thinking():
    # Real data from this machine: Ollama reports 'thinking' for qwen3:4b-instruct too.
    ms = [inst("qwen3:4b", 2.5, caps=("completion", "tools", "thinking")),
          inst("qwen3:4b-instruct", 2.5, caps=("completion", "tools", "thinking"))]
    rec = recommend_for_role("router", ms)
    assert rec["model"] == "qwen3:4b-instruct" and "non-thinking" in rec["reason"]
    assert recommend_for_role("router", ms[::-1])["model"] == "qwen3:4b-instruct"   # order must not matter


async def test_whole_test_deadline_reports_failure():
    class Hang(FakeProv):
        async def chat_raw(self, *a, **k):
            await asyncio.sleep(30)
    r = await run_model_test(Hang(), "m", timeout=0.05)
    assert r["ok"] is False and "timed out" in r["summary"]


async def test_cancellation_is_not_swallowed_into_a_result():
    started = asyncio.Event()

    class Hang(FakeProv):
        async def chat_raw(self, *a, **k):
            started.set()
            await asyncio.sleep(30)
    t = asyncio.create_task(run_model_test(Hang(), "m"))
    await asyncio.wait_for(started.wait(), 2)
    t.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t


async def test_sync_provider_fakes_are_still_accepted():
    class Sync:
        def show(self, model):
            return {"capabilities": []}

        def chat_raw(self, model, messages, options=None, tools=None):
            user = messages[-1]["content"]
            text = "pong" if "pong" in user else '{"ok": true}' if "JSON" in user else "1"
            return {"message": {"content": text}, "eval_count": 100, "eval_duration": int(1e9)}
    assert (await run_model_test(Sync(), "m"))["ok"] is True

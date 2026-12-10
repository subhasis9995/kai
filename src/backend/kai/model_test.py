"""'Test this model' button + per-role recommendations.

Checks what actually mattered in practice: speed (a 12B that spills to CPU is unusable), clean output
(qwen3 thinking mode leaked reasoning into replies), JSON discipline (the router and reflector need it),
and real tool calling (advertised capability is not proof)."""
import asyncio
import json
import logging
import re
import time

from . import aio
from .llm import aw

log = logging.getLogger("kai.model_test")


WEATHER_TOOL = {"type": "function", "function": {
    "name": "get_weather", "description": "Get the current weather for a city",
    "parameters": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}}}


def _text(raw):
    return ((raw.get("message") or {}).get("content") or "")


def _tps(raw, seconds):
    if raw.get("eval_count") and raw.get("eval_duration"):
        return round(raw["eval_count"] / (raw["eval_duration"] / 1e9), 1)
    n = (raw.get("usage") or {}).get("completion_tokens") or max(1, len(_text(raw)) // 4)
    return round(n / seconds, 1) if seconds > 0 else 0.0


def _json_ok(text):
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    m = re.search(r"\{.*\}", t, re.S)
    try:
        return bool(m) and json.loads(m.group(0)).get("ok") is True
    except (ValueError, AttributeError):
        return False


@aio.dual
async def run_model_test(provider, model: str, clock=time.perf_counter, timeout: float = 600.0) -> dict:  # noqa: ASYNC109 - forwarded to the transport, not a manual deadline
    """Probe speed / JSON discipline / clean output / tool calling. Never raises for a broken model (returns
    {ok: False, error}); a whole-test deadline (`timeout`) is reported the same way. Cancellation propagates."""
    result = {"ok": False, "model": model, "warnings": []}
    try:
        async with asyncio.timeout(timeout):
            await _probe(provider, model, clock, result)
    except TimeoutError:
        result["error"] = f"timed out after {timeout:.0f}s"
        result["summary"] = f"Test failed: {result['error']}"
        return result
    except Exception as e:  # noqa: BLE001 - a broken model must be a result, not a crash
        log.warning("model test failed: %s", type(e).__name__, exc_info=True)
        result["error"] = str(e)
        result["summary"] = f"Test failed: {e}"
        return result
    return _summarise(result)


async def _probe(provider, model, clock, result) -> None:
    try:
        caps = (await aw(provider.show(model))).get("capabilities", [])
    except Exception:  # noqa: BLE001 - capability info is optional
        caps = []
    result["capabilities"] = caps
    opts = {"num_predict": 160, "num_ctx": 4096}

    t0 = clock()
    raw = await aw(provider.chat_raw(model, [{"role": "user", "content": "Count from 1 to 40, separated by commas. Output only the numbers."}], opts))
    elapsed = clock() - t0
    result["tokens_per_s"], result["latency_s"] = _tps(raw, elapsed), round(elapsed, 2)

    raw = await aw(provider.chat_raw(model, [{"role": "system", "content": "Reply ONLY with JSON."},
                                              {"role": "user", "content": 'Return this JSON exactly: {"ok": true, "n": 3}'}], opts))
    result["json_ok"] = _json_ok(_text(raw))

    text = _text(await aw(provider.chat_raw(model, [{"role": "user", "content": "Reply with exactly one word: pong"}], opts)))
    result["clean_output"] = ("<think" not in text and "</think" not in text
                              and len(text.strip()) <= 40 and "pong" in text.lower())

    if "tools" in caps:
        raw = await aw(provider.chat_raw(model, [{"role": "user", "content": "What's the weather in Paris? Use the tool."}],
                                         opts, tools=[WEATHER_TOOL]))
        result["tool_calling"] = "yes" if (raw.get("message") or {}).get("tool_calls") else "no"
    else:
        result["tool_calling"] = "n/a"


def _summarise(result: dict) -> dict:
    w = result["warnings"]
    if not result["json_ok"]:
        w.append("Does not follow JSON instructions reliably (router / reflection roles may misbehave).")
    if not result["clean_output"]:
        w.append("Leaks reasoning into replies (thinking model?). Prefer a non-thinking variant for chat roles.")
    if result["tokens_per_s"] < 10:
        w.append(f"Slow: {result['tokens_per_s']} tokens/s. It probably does not fit your GPU.")
    if result["tool_calling"] == "no":
        w.append("Advertises tool calling but did not call the tool in the test.")
    result["ok"] = True
    result["summary"] = ("Good: fast, clean output and valid JSON." if not w
                         else "Works with caveats: " + " ".join(w))
    return result


# ---------------------------------------------------------------- recommendations
EMBED_PREF = ["nomic-embed-text", "mxbai-embed-large", "bge-m3", "embeddinggemma", "qwen3-embedding", "all-minilm"]
_VERDICT_RANK = {"gpu": 0, "partial": 1, "cpu": 2, "unknown": 3, "too_big": 4}


def _thinking(m: dict) -> bool:
    """Ollama flags qwen3:4b-instruct as 'thinking' although the -instruct variants do not think."""
    return "thinking" in m.get("capabilities", []) and "instruct" not in m["name"].lower()


def _is_embed(m: dict) -> bool:
    return "embedding" in m.get("capabilities", []) or bool(re.search(r"embed|bge-|minilm|(^|[-/])e5-", m["name"], re.I))


def recommend_for_role(role: str, installed: list[dict]):
    """installed: [{name, size_bytes, capabilities, fit:{verdict, gpu_pct}}]. Returns {model, reason} or None."""
    if role == "embeddings":
        cands = [m for m in installed if _is_embed(m)]
        if not cands:
            return None

        def pref(m):
            base = m["name"].split(":")[0]
            return EMBED_PREF.index(base) if base in EMBED_PREF else len(EMBED_PREF)
        best = min(cands, key=lambda m: (pref(m), m["size_bytes"]))
        return {"model": best["name"], "reason": "Embedding model installed on this machine."}

    cands = [m for m in installed if not _is_embed(m) and m["fit"]["verdict"] != "too_big"]
    if not cands:
        return None

    def key(m):
        v = m["fit"]["verdict"]
        return (_VERDICT_RANK[v], _thinking(m), -m["fit"].get("gpu_pct", 0) if v != "gpu" else 0,
                -m["size_bytes"] if v == "gpu" else m["size_bytes"], m["name"])
    best = min(cands, key=key)
    v, thinking = best["fit"]["verdict"], _thinking(best)
    if v == "gpu" and not thinking:
        reason = "Fits fully on your GPU and gives clean, non-thinking output."
    elif v == "gpu":
        reason = "Fits your GPU, but it is a thinking model (may leak reasoning); a non-thinking variant would be better."
    else:
        reason = f"Best installed option: {best['fit'].get('gpu_pct', 0)}% on GPU, so expect it to be slower."
    return {"model": best["name"], "reason": reason}

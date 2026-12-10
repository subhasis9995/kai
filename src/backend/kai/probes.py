"""Connectivity probes. Injectable runner/client so tests never touch network or spend money."""
import logging
import os
import shutil
import subprocess
from dataclasses import dataclass

import httpx

from . import aio, net
from .config import Config
from .errors import AppError, Timeout
from .llm import aw

log = logging.getLogger("kai.probes")

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"

@dataclass
class Result:
    name: str
    status: str  # ok | fail | skip
    detail: str = ""

async def _run(cmd, timeout, env=None):  # noqa: ASYNC109 - forwarded to the transport, not a manual deadline
    """CLI call without blocking the loop; the child is killed on timeout/cancellation."""
    return await aio.run_process(cmd, timeout=timeout, env=env)

async def _cli_probe(name, binary, prompt_flag, run, which, timeout, extra_env=None):  # noqa: ASYNC109 - forwarded to the transport, not a manual deadline
    exe = which(binary)
    if not exe:
        return Result(name, "fail", f"binary '{binary}' not found on PATH")
    try:
        kw = {"env": {**os.environ, **extra_env}} if extra_env else {}
        v = await aw(run([exe, "--version"], 30, **kw))
        r = await aw(run([exe, prompt_flag, "Reply with exactly: OK"], timeout, **kw))
    except (subprocess.TimeoutExpired, Timeout):
        return Result(name, "fail", f"timeout after {timeout}s")
    except (OSError, AppError) as e:
        return Result(name, "fail", str(e))
    if r.returncode != 0 or "OK" not in r.stdout:
        return Result(name, "fail", _clean(r.stdout or r.stderr) or f"exit {r.returncode}")
    return Result(name, "ok", f"{v.stdout.strip()} · headless reply OK")

def _clean(t):
    lines = [l for l in t.strip().splitlines() if "True color" not in l]
    return " ".join(lines)[:200]

@aio.dual
async def probe_claude(cfg: Config, run=_run, which=shutil.which, timeout=120):  # noqa: ASYNC109 - forwarded to the transport, not a manual deadline
    return await _cli_probe("claude-cli", cfg.claude_bin, "-p", run, which, timeout)

@aio.dual
async def probe_gemini(cfg: Config, run=_run, which=shutil.which, timeout=120):  # noqa: ASYNC109 - forwarded to the transport, not a manual deadline
    env = {"GEMINI_API_KEY": cfg.google_api_key} if cfg.google_api_key else None
    return await _cli_probe("gemini-cli", cfg.gemini_bin, "-p", run, which, timeout, env)

@aio.dual
async def probe_ollama(cfg: Config, client=None):
    client = client or net.client()
    try:
        tags = (await client.get(f"{cfg.ollama_host}/api/tags", timeout=30)).json()["models"]
        have = {m["name"] for m in tags} | {m["name"].split(":")[0] for m in tags}
        for m in (cfg.local_model, cfg.embed_model):
            if m not in have and m.split(":")[0] not in have:
                return Result("ollama", "fail", f"model missing: run `ollama pull {m}`")
        chat = await client.post(f"{cfg.ollama_host}/api/chat", timeout=120, json={
            "model": cfg.local_model, "stream": False,
            "messages": [{"role": "user", "content": "Reply with exactly: OK"}]})
        chat.raise_for_status()
        emb = await client.post(f"{cfg.ollama_host}/api/embed", timeout=120, json={"model": cfg.embed_model, "input": "hi"})
        emb.raise_for_status()
        return Result("ollama", "ok", f"chat={cfg.local_model} embed={cfg.embed_model}")
    except (httpx.HTTPError, KeyError, ValueError) as e:
        return Result("ollama", "fail", f"{type(e).__name__}: server down? start Ollama app. {e}"[:200])

@aio.dual
async def probe_google(cfg: Config, client=None):
    if not cfg.google_api_key:
        return Result("google-api", "skip", "GOOGLE_API_KEY empty in .env")
    client = client or net.client()
    try:
        r = await client.post(GEMINI_URL, headers={"x-goog-api-key": cfg.google_api_key}, timeout=60,
                        json={"contents": [{"parts": [{"text": "Reply with exactly: OK"}]}]})
        if r.status_code != 200:
            msg = r.json().get("error", {}).get("message", f"HTTP {r.status_code}") if r.content else f"HTTP {r.status_code}"
            return Result("google-api", "fail", msg.replace(cfg.google_api_key, "***")[:200])
        return Result("google-api", "ok", "gemini-2.5-flash reply OK")
    except httpx.HTTPError as e:
        return Result("google-api", "fail", f"{type(e).__name__}")

@aio.dual
async def run_all(cfg: Config, mock=False):
    """All probes concurrently (each is isolated; results keep a fixed order)."""
    if mock:
        return [Result(n, "ok", "mock") for n in ("claude-cli", "gemini-cli", "ollama", "google-api")]
    return await aio.gather_bounded([probe_claude(cfg), probe_gemini(cfg), probe_ollama(cfg), probe_google(cfg)], limit=4)

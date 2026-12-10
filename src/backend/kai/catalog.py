"""Model catalog: a curated Ollama list (sizes/params/quant resolved LIVE from the Ollama registry manifest,
cached locally for 7 days) plus Hugging Face GGUF search with per-quant file sizes.

Capability flags on curated entries are 'typical' hints only; for installed models the real capabilities
come from Ollama (`/api/show`) and the Test button verifies tool calling.
"""
import logging
import re
import time

import httpx

from . import aio, net
from .fit import estimate_fit
from .store import Store

log = logging.getLogger("kai.catalog")
REGISTRY = "https://registry.ollama.ai"
HF = "https://huggingface.co"
TTL = 7 * 24 * 3600
_ORDER = ["gpu", "partial", "cpu", "too_big", "unknown"]


class CatalogError(Exception):
    pass


# (id, family, kind, description, tools, thinking, vision)
_ROWS = [
    ("qwen3:4b-instruct", "Qwen3", "chat", "Non-thinking 4B. Fast, clean output. Best all-round pick for routing and chat on a 6 GB GPU.", 1, 0, 0),
    ("qwen3:0.6b", "Qwen3", "chat", "Tiny reasoning model.", 1, 1, 0),
    ("qwen3:1.7b", "Qwen3", "chat", "Small reasoning model.", 1, 1, 0),
    ("qwen3:4b", "Qwen3", "chat", "4B with thinking mode (can leak reasoning into replies).", 1, 1, 0),
    ("qwen3:8b", "Qwen3", "chat", "Stronger 8B with thinking mode.", 1, 1, 0),
    ("qwen3:14b", "Qwen3", "chat", "14B, strong tool calling; needs a big GPU.", 1, 1, 0),
    ("qwen3:30b", "Qwen3", "chat", "30B mixture-of-experts.", 1, 1, 0),
    ("gemma3:270m", "Gemma 3", "chat", "Tiny Google model for very simple tasks.", 0, 0, 0),
    ("gemma3:1b", "Gemma 3", "chat", "Small Google model.", 0, 0, 0),
    ("gemma3:4b", "Gemma 3", "chat", "Google 4B with image input. No tool calling.", 0, 0, 1),
    ("gemma3:12b", "Gemma 3", "chat", "Google 12B with image input. No tool calling.", 0, 0, 1),
    ("gemma4:e2b", "Gemma 4", "chat", "Gemma 4 effective-2B edge model (large file: includes audio/vision).", 1, 1, 1),
    ("gemma4:e4b", "Gemma 4", "chat", "Gemma 4 effective-4B edge model (large file).", 1, 1, 1),
    ("gemma4:12b", "Gemma 4", "chat", "Gemma 4 12B, tools + thinking + vision.", 1, 1, 1),
    ("gemma4:26b", "Gemma 4", "chat", "Gemma 4 26B.", 1, 1, 1),
    ("llama3.2:1b", "Llama 3.2", "chat", "Meta 1B, very fast.", 1, 0, 0),
    ("llama3.2:3b", "Llama 3.2", "chat", "Meta 3B, good small all-rounder.", 1, 0, 0),
    ("llama3.1:8b", "Llama 3.1", "chat", "Meta 8B workhorse.", 1, 0, 0),
    ("llama3.3:70b", "Llama 3.3", "chat", "Meta 70B (needs a workstation).", 1, 0, 0),
    ("mistral:7b", "Mistral", "chat", "Classic Mistral 7B.", 1, 0, 0),
    ("mistral-nemo:12b", "Mistral", "chat", "Mistral NeMo 12B, 128k context.", 1, 0, 0),
    ("ministral-3:3b", "Ministral 3", "chat", "Mistral small edge model.", 1, 0, 0),
    ("ministral-3:8b", "Ministral 3", "chat", "Mistral 8B edge model.", 1, 0, 0),
    ("phi4-mini:3.8b", "Phi-4", "chat", "Microsoft 3.8B, strong reasoning for its size.", 1, 0, 0),
    ("phi4:14b", "Phi-4", "chat", "Microsoft 14B.", 0, 0, 0),
    ("deepseek-r1:1.5b", "DeepSeek R1", "reasoning", "Distilled reasoning model (always thinks).", 0, 1, 0),
    ("deepseek-r1:8b", "DeepSeek R1", "reasoning", "Distilled reasoning 8B.", 0, 1, 0),
    ("deepseek-r1:14b", "DeepSeek R1", "reasoning", "Distilled reasoning 14B.", 0, 1, 0),
    ("gpt-oss:20b", "gpt-oss", "reasoning", "OpenAI open-weight 20B reasoning model.", 1, 1, 0),
    ("qwen2.5-coder:1.5b", "Qwen2.5 Coder", "coder", "Small code model.", 1, 0, 0),
    ("qwen2.5-coder:3b", "Qwen2.5 Coder", "coder", "Code model 3B.", 1, 0, 0),
    ("qwen2.5-coder:7b", "Qwen2.5 Coder", "coder", "Code model 7B.", 1, 0, 0),
    ("qwen3-coder:30b", "Qwen3 Coder", "coder", "Code model 30B mixture-of-experts.", 1, 0, 0),
    ("smollm2:360m", "SmolLM2", "chat", "Very small HF model.", 0, 0, 0),
    ("smollm2:1.7b", "SmolLM2", "chat", "Small HF model.", 0, 0, 0),
    ("granite3.3:2b", "Granite 3.3", "chat", "IBM 2B.", 1, 0, 0),
    ("granite3.3:8b", "Granite 3.3", "chat", "IBM 8B.", 1, 0, 0),
    ("olmo-3:7b", "OLMo 3", "chat", "Fully open 7B (Ai2).", 0, 0, 0),
    ("nemotron-3-nano:4b", "Nemotron", "chat", "NVIDIA 4B.", 0, 0, 0),
    ("nomic-embed-text", "Nomic", "embed", "Default embedding model (fast, 8k context).", 0, 0, 0),
    ("mxbai-embed-large", "mxbai", "embed", "Larger, more accurate embeddings.", 0, 0, 0),
    ("all-minilm", "MiniLM", "embed", "Tiny embedding model.", 0, 0, 0),
    ("bge-m3", "BGE", "embed", "Multilingual embeddings.", 0, 0, 0),
    ("embeddinggemma", "Gemma", "embed", "Google embedding model.", 0, 0, 0),
    ("qwen3-embedding:0.6b", "Qwen3", "embed", "Qwen3 embedding model.", 0, 0, 0),
]
CURATED = [{"id": i, "family": f, "kind": k, "desc": d,
            "capabilities": [c for c, on in (("tools", t), ("thinking", th), ("vision", v)) if on]}
           for (i, f, k, d, t, th, v) in _ROWS]
_BY_ID = {c["id"]: c for c in CURATED}


# ------------------------------------------------------------------ registry
async def _get(client, url: str, **kw) -> httpx.Response:
    """GET with an explicit timeout and redirects on. TEMPORARY: a legacy sync httpx.Client (not-yet-migrated caller) is
    driven through a thread hop; the shared async client is used when `client` is None."""
    kw.setdefault("timeout", 20)
    kw.setdefault("follow_redirects", True)
    if isinstance(client, httpx.Client):
        return await aio.run_blocking(lambda: client.get(url, **kw))
    return await (client or net.client()).get(url, **kw)


class Catalog:
    def __init__(self, store: Store, client: httpx.AsyncClient | None = None, now=None):
        self.st = store
        self.client = client            # None -> the shared net client (created lazily on the running loop)
        self.now = now or time.time

    async def _fetch(self, model_id: str):
        """Network only. Returns {size_bytes, params, quant} or None."""
        if model_id.startswith("hf.co/"):
            return None
        name, _, tag = model_id.partition(":")
        tag = tag or "latest"
        base = f"{REGISTRY}/v2/{name if '/' in name else 'library/' + name}"
        try:
            r = await _get(self.client, f"{base}/manifests/{tag}",
                                headers={"Accept": "application/vnd.docker.distribution.manifest.v2+json"})
            if r.status_code != 200:
                return None
            m = r.json()
            size = sum(layer["size"] for layer in m["layers"]) + m["config"]["size"]
            cfg = {}
            b = await _get(self.client, f"{base}/blobs/{m['config']['digest']}")
            if b.status_code == 200:
                cfg = b.json()
            return {"size_bytes": size, "params": str(cfg.get("model_type", "")), "quant": str(cfg.get("file_type", ""))}
        except (httpx.HTTPError, ValueError, KeyError):
            return None

    def _cache(self) -> dict:
        return self.st.get_setting("catalog.meta", {}) or {}

    @aio.dual
    async def resolve(self, model_id: str):
        return (await self.resolve_many([model_id])).get(model_id)

    @aio.dual
    async def resolve_many(self, ids) -> dict:
        """Registry metadata for `ids` (cached). Fetches run concurrently (bounded); one failure never stops the rest."""
        cache, now, out, todo = self._cache(), self.now(), {}, []
        for i in ids:
            c = cache.get(i)
            if c and now - c["ts"] < TTL:
                out[i] = {k: c[k] for k in ("size_bytes", "params", "quant")}
            else:
                todo.append(i)
        if todo:
            fetched = await aio.gather_bounded([self._fetch(i) for i in todo], limit=8, return_exceptions=True)
            for i, f in zip(todo, fetched, strict=True):
                if isinstance(f, Exception):
                    log.warning("catalog fetch %s failed: %s", i, type(f).__name__)
                    f = None
                if f:
                    cache[i] = {**f, "ts": now}
                    out[i] = f
                elif i in cache:  # registry unreachable: stale beats nothing
                    out[i] = {k: cache[i][k] for k in ("size_bytes", "params", "quant")}
            await self.st.a.set_setting("catalog.meta", cache)
        return out

    @aio.dual
    async def entries(self, hw: dict, installed, q: str = "", kind: str | None = None, fits_only: bool = False,
                ids=None, reclaim_mb: int = 0) -> list[dict]:
        ids = list(ids) if ids is not None else [c["id"] for c in CURATED]
        meta = await self.resolve_many(ids)
        inst = set(installed)
        rows = []
        for i in ids:
            base = _BY_ID.get(i, {"id": i, "family": "", "kind": "chat", "desc": "", "capabilities": []})
            m = meta.get(i) or {"size_bytes": 0, "params": "", "quant": ""}
            rows.append({**base, **m, "capabilities_source": "typical",
                         "installed": i in inst or f"{i}:latest" in inst,
                         "fit": estimate_fit(m["size_bytes"], hw, reclaim_mb=reclaim_mb)})
        if q:
            ql = q.lower()
            rows = [r for r in rows if ql in r["id"].lower() or ql in r["family"].lower() or ql in r["desc"].lower()]
        if kind:
            rows = [r for r in rows if r["kind"] == kind]
        if fits_only:
            rows = [r for r in rows if r["fit"]["verdict"] == "gpu"]
        rows.sort(key=lambda r: (_ORDER.index(r["fit"]["verdict"]),
                                 -r["size_bytes"] if r["fit"]["verdict"] == "gpu" else r["size_bytes"]))
        return rows


# --------------------------------------------------------------- Hugging Face
_QUANT = re.compile(r"(?:^|[-_.])((?:IQ|Q)\d(?:_[A-Za-z0-9]+)+|BF16|F16|F32)$", re.I)
_SHARD = re.compile(r"-\d{5}-of-\d{5}", re.I)
_REPO = re.compile(r"^[A-Za-z0-9][\w.-]*/[\w.-]+$")


def quant_of(filename: str):
    stem = re.sub(r"\.gguf$", "", filename, flags=re.I)
    m = _QUANT.search(stem)
    return m.group(1).upper() if m else None


@aio.dual
async def hf_search(query: str, client: httpx.AsyncClient | None, limit: int = 20) -> list[dict]:
    if not query.strip():
        return []
    try:
        r = await _get(client, f"{HF}/api/models", params={"search": query.strip(), "filter": "gguf", "sort": "downloads",
                                                   "direction": "-1", "limit": limit})
        r.raise_for_status()
        rows = r.json()
    except (httpx.HTTPError, ValueError) as e:
        raise CatalogError(f"Hugging Face unreachable: {e}") from e
    return [{"repo": m["id"], "downloads": m.get("downloads", 0), "likes": m.get("likes", 0),
             "vision": "image-text-to-text" in (m.get("tags") or []) or m.get("pipeline_tag") == "image-text-to-text"}
            for m in rows]


@aio.dual
async def hf_files(repo: str, client: httpx.AsyncClient | None) -> list[dict]:
    if not _REPO.match(repo or ""):
        raise CatalogError("repo must look like owner/name")
    try:
        r = await _get(client, f"{HF}/api/models/{repo}/tree/main")
        r.raise_for_status()
        rows = r.json()
    except (httpx.HTTPError, ValueError) as e:
        raise CatalogError(f"Hugging Face unreachable: {e}") from e
    out = []
    for f in rows:
        path = f.get("path", "")
        if f.get("type") != "file" or not path.lower().endswith(".gguf") or "/" in path:
            continue
        if path.lower().startswith("mmproj") or _SHARD.search(path):
            continue
        q = quant_of(path)
        if not q:
            continue
        size = (f.get("lfs") or {}).get("size") or f.get("size", 0)
        out.append({"file": path, "quant": q, "size_bytes": size, "tag": f"hf.co/{repo}:{q}",
                    "sha256": (f.get("lfs") or {}).get("oid")})
    return sorted(out, key=lambda x: x["size_bytes"])


import httpx
import pytest

from kai.catalog import CURATED, Catalog, CatalogError, hf_files, hf_search, quant_of
from kai.store import Store

GB = 1_000_000_000
HW = {"gpu": {"name": "RTX", "vram_total_mb": 6144, "vram_used_mb": 700, "vram_free_mb": 5444},
      "ram_total_gb": 31.3, "ram_free_gb": 18.0, "cpu_threads": 16}


class Registry:
    """Fake registry.ollama.ai: manifests + config blobs. Counts requests."""

    def __init__(self, models, down=False):
        self.models, self.down, self.hits = models, down, 0

    def __call__(self, req):
        self.hits += 1
        if self.down:
            raise httpx.ConnectError("offline")
        path = req.url.path
        if "/manifests/" in path:
            name, tag = path.split("/v2/library/")[1].split("/manifests/")
            m = self.models.get(f"{name}:{tag}")
            if not m:
                return httpx.Response(404)
            return httpx.Response(200, json={"config": {"digest": f"sha256:{name}{tag}", "size": 100},
                                             "layers": [{"size": m["size"] - 100 - 50}, {"size": 50}]})
        if "/blobs/" in path:
            digest = path.rsplit("/", 1)[1].replace("sha256:", "")
            for k, m in self.models.items():
                if digest == k.replace(":", ""):
                    return httpx.Response(200, json={"model_type": m["params"], "file_type": m["quant"], "model_family": "x"})
        return httpx.Response(404)


MODELS = {
    "qwen3:4b-instruct": {"size": int(2.5 * GB), "params": "4.0B", "quant": "Q4_K_M"},
    "gemma4:12b": {"size": int(7.6 * GB), "params": "11.9B", "quant": "Q4_K_M"},
    "qwen3:30b": {"size": int(18.5 * GB), "params": "30.5B", "quant": "Q4_K_M"},
    "nomic-embed-text:latest": {"size": int(0.27 * GB), "params": "137M", "quant": "F16"},
}


@pytest.fixture
def st(tmp_path):
    return Store(tmp_path / "k.db")


def cat(st, reg=None, now=lambda: 1_000_000.0):
    reg = reg or Registry(MODELS)
    return Catalog(st, client=httpx.AsyncClient(transport=httpx.MockTransport(reg)), now=now), reg


def test_curated_list_is_sane():
    ids = [c["id"] for c in CURATED]
    assert len(ids) == len(set(ids)) >= 30
    assert all(c["kind"] in ("chat", "reasoning", "coder", "embed") and c["desc"] for c in CURATED)
    assert {"qwen3:4b-instruct", "gemma4:12b", "nomic-embed-text"} <= set(ids)


async def test_resolve_reads_size_params_quant_from_registry(st):
    c, _ = cat(st)
    assert await c.resolve("qwen3:4b-instruct") == {"size_bytes": int(2.5 * GB), "params": "4.0B", "quant": "Q4_K_M"}


async def test_bare_name_means_latest_tag(st):
    c, _ = cat(st)
    assert (await c.resolve("nomic-embed-text"))["quant"] == "F16"


async def test_resolve_is_cached_and_refreshes_after_ttl(st):
    t = {"now": 1_000_000.0}
    c, reg = cat(st, now=lambda: t["now"])
    await c.resolve("gemma4:12b")
    hits = reg.hits
    await c.resolve("gemma4:12b")
    assert reg.hits == hits                       # served from local cache
    t["now"] += 8 * 24 * 3600                     # > 7 days
    await c.resolve("gemma4:12b")
    assert reg.hits > hits


async def test_resolve_unknown_model_is_none(st):
    assert await cat(st)[0].resolve("nope:1b") is None


async def test_registry_down_returns_none_or_stale_cache(st):
    c, reg = cat(st)
    assert await c.resolve("gemma4:12b") is not None
    reg.down = True
    t = {"now": 1_000_000.0 + 30 * 24 * 3600}
    stale = Catalog(st, client=httpx.AsyncClient(transport=httpx.MockTransport(reg)), now=lambda: t["now"])
    assert (await stale.resolve("gemma4:12b"))["size_bytes"] == int(7.6 * GB)   # stale beats nothing
    assert await stale.resolve("qwen3:30b") is None                            # never cached -> None, no crash


async def test_entries_have_fit_installed_flag_and_sorting(st):
    c, _ = cat(st)
    rows = await c.entries(HW, installed={"qwen3:4b-instruct", "nomic-embed-text:latest"}, ids=list(MODELS) + ["nomic-embed-text"])
    by = {r["id"]: r for r in rows}
    assert by["qwen3:4b-instruct"]["fit"]["verdict"] == "gpu" and by["qwen3:4b-instruct"]["installed"] is True
    assert by["gemma4:12b"]["fit"]["verdict"] == "partial" and by["gemma4:12b"]["installed"] is False
    assert by["nomic-embed-text"]["installed"] is True          # 'name' matches installed 'name:latest'
    verdicts = [r["fit"]["verdict"] for r in rows]
    assert verdicts == sorted(verdicts, key=["gpu", "partial", "cpu", "too_big", "unknown"].index)


async def test_entries_filter_query_kind_and_fits_only(st):
    c, _ = cat(st)
    ids = list(MODELS) + ["nomic-embed-text"]
    assert [r["id"] for r in await c.entries(HW, set(), ids=ids, q="gemma")] == ["gemma4:12b"]
    assert {r["id"] for r in await c.entries(HW, set(), ids=ids, kind="embed")} == {"nomic-embed-text:latest", "nomic-embed-text"} or \
        all(r["kind"] == "embed" for r in await c.entries(HW, set(), ids=ids, kind="embed"))
    only = await c.entries(HW, set(), ids=ids, fits_only=True)
    assert only and all(r["fit"]["verdict"] == "gpu" for r in only)


async def test_entries_without_registry_still_list_models_with_unknown_fit(st):
    reg = Registry(MODELS, down=True)
    c, _ = cat(st, reg)
    rows = await c.entries(HW, set(), ids=["gemma4:12b"])
    assert rows[0]["fit"]["verdict"] == "unknown" and rows[0]["size_bytes"] == 0


async def test_capability_hints_are_marked_typical(st):
    c, _ = cat(st)
    r = (await c.entries(HW, set(), ids=["qwen3:4b-instruct"]))[0]
    assert "capabilities" in r and r["capabilities_source"] == "typical"


# ---------------------------------------------------------------- Hugging Face
@pytest.mark.parametrize("name,expected", [
    ("Qwen3.5-4B-Q4_K_M.gguf", "Q4_K_M"), ("model-IQ4_XS.gguf", "IQ4_XS"), ("x-BF16.gguf", "BF16"),
    ("x-f16.gguf", "F16"), ("foo.gguf", None), ("x-Q8_0.gguf", "Q8_0"), ("x-Q3_K_S.gguf", "Q3_K_S"),
    ("gemma-3-4b-it-UD-Q4_K_XL.gguf", "Q4_K_XL")])
def test_quant_of(name, expected):
    assert quant_of(name) == expected


def hf_client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_hf_search_normalises_and_sends_gguf_filter():
    seen = {}

    def h(req):
        seen.update(dict(req.url.params))
        return httpx.Response(200, json=[
            {"id": "unsloth/Qwen3.5-4B-GGUF", "downloads": 900, "likes": 12, "tags": ["gguf", "image-text-to-text"], "lastModified": "2026-03-02"},
            {"id": "bartowski/x-GGUF", "downloads": 5, "likes": 0, "tags": ["gguf"]}])
    out = await hf_search("qwen 4b", hf_client(h))
    assert seen["filter"] == "gguf" and seen["sort"] == "downloads" and seen["search"] == "qwen 4b"
    assert out[0] == {"repo": "unsloth/Qwen3.5-4B-GGUF", "downloads": 900, "likes": 12, "vision": True}
    assert out[1]["vision"] is False


async def test_hf_search_empty_query_returns_empty_without_request():
    def h(req):
        raise AssertionError("no request expected")
    assert await hf_search("   ", hf_client(h)) == []


async def test_hf_search_failure_raises_catalog_error():
    def h(req):
        raise httpx.ConnectError("offline")
    with pytest.raises(CatalogError, match="Hugging Face"):
        await hf_search("x", hf_client(h))
    with pytest.raises(CatalogError):
        await hf_search("x", hf_client(lambda r: httpx.Response(500)))


async def test_hf_files_lists_single_file_quants_with_pull_tags():
    rows = [{"type": "file", "path": ".gitattributes", "size": 10},
            {"type": "file", "path": "m-Q4_K_M.gguf", "size": 2_740_000_000, "lfs": {"size": 2_740_000_000}},
            {"type": "file", "path": "m-Q8_0.gguf", "size": 4_000_000_000},
            {"type": "file", "path": "mmproj-F16.gguf", "size": 600_000_000},                 # vision projector, not a model
            {"type": "file", "path": "big-Q4_K_M-00001-of-00003.gguf", "size": 9_000_000_000},  # split shard
            {"type": "directory", "path": "BF16"},
            {"type": "file", "path": "README.md", "size": 5}]
    out = await hf_files("u/m-GGUF", hf_client(lambda r: httpx.Response(200, json=rows)))
    assert [(f["quant"], f["size_bytes"], f["tag"]) for f in out] == [
        ("Q4_K_M", 2_740_000_000, "hf.co/u/m-GGUF:Q4_K_M"), ("Q8_0", 4_000_000_000, "hf.co/u/m-GGUF:Q8_0")]


async def test_hf_files_rejects_bad_repo_names():
    def h(req):
        raise AssertionError("must not call the network")
    for bad in ["", "no-slash", "../etc/passwd", "a/b/c", "a/b?x=1"]:
        with pytest.raises(CatalogError):
            await hf_files(bad, hf_client(h))


async def test_registry_timeout_is_swallowed_to_none(st):
    def slow(req):
        raise httpx.ReadTimeout("slow")
    c = Catalog(st, client=httpx.AsyncClient(transport=httpx.MockTransport(slow)))
    assert await c.resolve("gemma4:12b") is None


async def test_hf_timeout_maps_to_catalog_error():
    def slow(req):
        raise httpx.ConnectTimeout("slow")
    with pytest.raises(CatalogError):
        await hf_search("x", hf_client(slow))


async def test_legacy_sync_client_is_still_accepted(st):
    c = Catalog(st, client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(404))))
    assert await c.resolve("nope:1b") is None


async def test_resolve_many_cancellation_propagates(st):
    import asyncio
    started = asyncio.Event()

    async def hang(req):
        started.set()
        await asyncio.sleep(30)
    c = Catalog(st, client=httpx.AsyncClient(transport=httpx.MockTransport(hang)))
    t = asyncio.create_task(c.resolve_many(["a:1", "b:1"]))
    await started.wait()
    t.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t

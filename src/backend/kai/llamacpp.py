"""llama.cpp runtime discovery: which build fits this machine, and exactly what would be downloaded.

Trust rules: only assets under github.com/ggml-org/llama.cpp release downloads, and only assets that carry a
published SHA-256 digest (verified after download by the installer)."""
import asyncio
import contextlib
import json
import logging
import shutil
import time
from pathlib import Path

import httpx

from . import aio, net
from .downloader import CHUNK, DownloadError, download_file, safe_extract
from .errors import ExternalServiceError
from .llm import acall, aiter_any, aw

log = logging.getLogger("kai.llamacpp")


class LlamaRuntimeError(ExternalServiceError, RuntimeError):
    """The llama.cpp runtime could not be discovered / installed / started. Still a RuntimeError for older callers."""

GITHUB_API = "https://api.github.com/repos/ggml-org/llama.cpp/releases"
DOWNLOAD_PREFIX = "https://github.com/ggml-org/llama.cpp/releases/download/"


def pick_variants(hw: dict) -> list[dict]:
    """Ordered candidates for this machine; the first is the recommendation."""
    cuda, gpu = hw.get("cuda_version"), hw.get("gpu")
    out = []
    if gpu and cuda and cuda >= 13.4:
        out.append(("cuda-13.4", "NVIDIA CUDA 13.4 build: fastest on NVIDIA GPUs (needs a driver supporting CUDA 13.4+)."))
    if gpu and cuda and cuda >= 12.4:
        out.append(("cuda-12.4", "NVIDIA CUDA 12.4 build: fastest on NVIDIA GPUs; bundles the CUDA runtime (larger download)."))
    if gpu:
        out.append(("vulkan", "Vulkan build: works on any GPU, small download, somewhat slower than CUDA."))
    out.append(("cpu", "CPU-only build: works everywhere, but much slower than running on a GPU."))
    return [{"variant": v, "reason": r, "recommended": i == 0} for i, (v, r) in enumerate(out)]


@aio.dual
async def find_release(client: httpx.AsyncClient | None = None) -> dict:
    """Newest non-draft release that ships Windows binaries. (llama.cpp tags are bNNNN and are all 'prerelease',
    so GitHub's /latest endpoint is not usable.)"""
    try:
        r = await (client or net.client()).get(GITHUB_API, params={"per_page": 10}, timeout=20,
                                               headers={"Accept": "application/vnd.github+json"})
        if r.status_code != 200:
            raise LlamaRuntimeError(f"GitHub returned HTTP {r.status_code}", retryable=r.status_code >= 500)
        releases = r.json()
    except (httpx.HTTPError, ValueError) as e:
        raise LlamaRuntimeError(f"cannot reach GitHub: {e}", cause=e) from e
    for rel in releases:
        if rel.get("draft"):
            continue
        assets = {a["name"]: {"size_bytes": a.get("size", 0),
                              "sha256": (a.get("digest") or "").removeprefix("sha256:") or None,
                              "url": a.get("browser_download_url", "")}
                  for a in rel.get("assets", []) if "-bin-win-" in a["name"]}
        if assets:
            return {"tag": rel["tag_name"], "assets": assets}
    raise LlamaRuntimeError("no llama.cpp release with Windows binaries found", retryable=False)


def plan_install(release: dict, variant: str) -> dict:
    """Exactly which files an install would download (shown to the user before anything happens)."""
    tag, assets = release["tag"], release["assets"]
    wanted = [f"llama-{tag}-bin-win-{variant}-x64.zip"]
    if variant.startswith("cuda-"):
        wanted.append(f"cudart-llama-bin-win-{variant}-x64.zip")
    out = []
    for name in wanted:
        a = assets.get(name)
        if not a:
            raise LookupError(f"{name} is not part of release {tag}")
        if not a["url"].startswith(DOWNLOAD_PREFIX):
            raise ValueError(f"refusing {name}: not an official llama.cpp release URL")
        if not a["sha256"]:
            raise ValueError(f"refusing {name}: no published checksum to verify against")
        out.append({"name": name, "url": a["url"], "size_bytes": a["size_bytes"], "sha256": a["sha256"]})
    return {"tag": tag, "variant": variant, "assets": out, "total_bytes": sum(a["size_bytes"] for a in out)}


# --------------------------------------------------------------------- installer
BINARY = "llama-server.exe"


class RuntimeInstaller:
    """Installs a llama.cpp build under <root>/llama.cpp/<tag>-<variant>/ and remembers the active one."""

    def __init__(self, root, client: httpx.AsyncClient | None, hw_fn, now=time.time, chunk: int = CHUNK, release_ttl: int = 3600):
        self.root, self.client, self.hw_fn, self.now = Path(root), client, hw_fn, now
        self.chunk, self.ttl = chunk, release_ttl
        self._release, self._release_at = None, 0.0

    # ------------------------------------------------------------- discovery
    @aio.dual
    async def release(self) -> dict:
        if self._release is None or self.now() - self._release_at > self.ttl:
            self._release, self._release_at = await aw(find_release(self.client)), self.now()
        return self._release

    @aio.dual
    async def plan(self) -> dict:
        rel, hw = await self.release(), await acall(self.hw_fn)
        variants = []
        for v in pick_variants(hw):
            try:
                p = plan_install(rel, v["variant"])
                variants.append({**v, "available": True, "total_bytes": p["total_bytes"],
                                 "assets": [{"name": a["name"], "size_bytes": a["size_bytes"]} for a in p["assets"]],
                                 "error": None})
            except (LookupError, ValueError) as e:
                variants.append({**v, "available": False, "total_bytes": 0, "assets": [], "error": str(e)})
        return {"tag": rel["tag"], "source": DOWNLOAD_PREFIX, "variants": variants}

    # ---------------------------------------------------------------- status
    @property
    def _base(self) -> Path:
        return self.root / "llama.cpp"

    def _active(self):
        try:
            return json.loads((self._base / "active.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def binary_path(self):
        a = self._active()
        if not a:
            return None
        exe = self._base / a["binary"]
        return exe if exe.exists() else None

    def status(self) -> dict:
        a, exe = self._active(), self.binary_path()
        if not a or not exe:
            return {"installed": False, "tag": None, "variant": None, "path": None, "binary": None}
        return {"installed": True, "tag": a["tag"], "variant": a["variant"], "path": str(exe.parent), "binary": str(exe)}

    # --------------------------------------------------------------- install
    def _activate(self, tag, variant, exe: Path):
        (self._base).mkdir(parents=True, exist_ok=True)
        tmp = self._base / "active.json.tmp"
        tmp.write_text(json.dumps({"tag": tag, "variant": variant, "binary": exe.relative_to(self._base).as_posix()}),
                       encoding="utf-8")
        tmp.replace(self._base / "active.json")

    @contextlib.asynccontextmanager
    async def _http(self):
        """Injected client (tests), else a dedicated redirect-following client (release assets redirect to a CDN)."""
        if self.client is not None:
            yield self.client
        else:
            async with net.new_client(follow_redirects=True) as c:
                yield c

    @aio.dual_stream
    async def install(self, variant: str):
        """Progress events. Nothing becomes active unless every check passes; on cancel/error the temp dir is removed
        (the downloaded `.part` stays so the next attempt resumes)."""
        try:
            plan = plan_install(await self.release(), variant)
        except (LookupError, ValueError) as e:
            raise LlamaRuntimeError(str(e), retryable=False, cause=e) from e
        final = self._base / f"{plan['tag']}-{variant}"
        existing = await aio.run_blocking(lambda: next(final.rglob(BINARY), None) if final.exists() else None)
        if existing:
            await aio.run_blocking(self._activate, plan["tag"], variant, existing)
            yield {"status": "success"}
            return
        tmp = self._base / f"{plan['tag']}-{variant}.tmp"
        await aio.run_blocking(lambda: shutil.rmtree(tmp, ignore_errors=True))
        zips = []
        try:
            async with self._http() as http:
                for a in plan["assets"]:
                    dest = self.root / "downloads" / a["name"]
                    src = aiter_any(download_file(http, a["url"], dest, sha256=a["sha256"], size=a["size_bytes"],
                                                  allow=(DOWNLOAD_PREFIX,), chunk=self.chunk))
                    try:
                        async for ev in src:
                            if ev.get("status") != "success":
                                yield ev
                    finally:
                        await src.aclose()
                    zips.append(dest)
            yield {"status": "extracting"}
            for z in zips:
                await aio.run_blocking(safe_extract, z, tmp)
            exe = await aio.run_blocking(lambda: next(tmp.rglob(BINARY), None))
            if exe is None:
                raise DownloadError(f"the archive does not contain {BINARY}")

            def promote():
                shutil.rmtree(final, ignore_errors=True)
                tmp.replace(final)
                self._activate(plan["tag"], variant, next(final.rglob(BINARY)))
            await aio.run_blocking(promote)
        except BaseException:                       # includes cancellation: clean the half-extracted tree, re-raise
            await asyncio.shield(aio.run_blocking(lambda: shutil.rmtree(tmp, ignore_errors=True)))
            raise
        for z in zips:
            await aio.run_blocking(lambda z=z: z.unlink(missing_ok=True))
        yield {"status": "success"}

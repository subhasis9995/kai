"""The GGUF library used by the direct engine: <home>/models/*.gguf.

Sources: Hugging Face (sha256 from the Hub), or Import from Ollama (Ollama's model blobs ARE GGUF files, so an
already-downloaded model is reused via hard link, or a progress-reporting copy when linking is impossible)."""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
from pathlib import Path

import httpx

from . import aio, net
from .catalog import hf_files, quant_of
from .downloader import CHUNK, download_file
from .llm import aiter_any, aw

HF_PREFIX = "https://huggingface.co/"
_HF_TAG = re.compile(r"^hf\.co/([A-Za-z0-9][\w.-]*)/([\w.-]+):([A-Za-z0-9_]+)$")
_SAFE_NAME = re.compile(r"^[^\\/:*?\"<>|\x00]+\.gguf$", re.I)
_OLLAMA_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}$")
MODEL_LAYER = "application/vnd.ollama.image.model"


def default_ollama_dir() -> Path:
    return Path(os.environ.get("OLLAMA_MODELS") or Path.home() / ".ollama" / "models")


class LocalModels:
    def __init__(self, models_dir, client: httpx.AsyncClient | None = None, ollama_dir=None):
        self.dir = Path(models_dir)
        self._client = client
        self.ollama_dir = Path(ollama_dir) if ollama_dir else default_ollama_dir()

    @contextlib.asynccontextmanager
    async def _http(self):
        """Injected client (tests), else a dedicated redirect-following client (HF download URLs redirect to a CDN;
        the downloader re-checks every host) that is closed when the download ends."""
        if self._client is not None:
            yield self._client
        else:
            async with net.new_client(follow_redirects=True) as c:
                yield c

    # ---------------------------------------------------------------- library
    def list(self) -> list[dict]:
        if not self.dir.exists():
            return []
        rows = [{"name": f.name, "path": str(f), "size_bytes": f.stat().st_size, "quant": quant_of(f.name) or ""}
                for f in sorted(self.dir.glob("*.gguf"), key=lambda p: p.name.lower()) if f.is_file()]
        return rows

    def path_of(self, name: str) -> Path:
        if not _SAFE_NAME.match(name or "") or name in (".", "..") or Path(name).name != name:
            raise ValueError(f"not a valid model file name: {name!r}")
        p = self.dir / name
        if not p.is_file():
            raise FileNotFoundError(name)
        return p

    def delete(self, name: str):
        self.path_of(name).unlink()

    # --------------------------------------------------------- Hugging Face
    @aio.dual_stream
    async def download_hf(self, tag: str):
        """Progress events for an HF GGUF download. Closing/cancelling the generator keeps the `.part` file (resume)."""
        m = _HF_TAG.match(tag or "")
        if not m:
            raise ValueError(f"expected hf.co/<owner>/<repo>:<quant>, got {tag!r}")
        owner, repo, quant = m.groups()
        async with self._http() as http:
            files = await aw(hf_files(f"{owner}/{repo}", http))
            pick = next((f for f in files if f["quant"].lower() == quant.lower()), None)
            if not pick:
                raise LookupError(f"{owner}/{repo} has no {quant} file (available: {', '.join(f['quant'] for f in files) or 'none'})")
            url = f"{HF_PREFIX}{owner}/{repo}/resolve/main/{pick['file']}"
            src = aiter_any(download_file(http, url, self.dir / pick["file"], sha256=pick.get("sha256"),
                                          size=pick["size_bytes"] or None, allow=(HF_PREFIX,)))
            try:
                async for ev in src:
                    yield ev
            finally:
                await src.aclose()

    # ----------------------------------------------------------------- Ollama
    def ollama_models(self) -> list[dict]:
        root = self.ollama_dir / "manifests"
        out = []
        if not root.exists():
            return out
        for f in sorted(p for p in root.rglob("*") if p.is_file()):
            parts = f.relative_to(root).parts
            if len(parts) < 4:
                continue
            host, ns, name, tag = parts[0], parts[1], "/".join(parts[2:-1]), parts[-1]
            try:
                layers = json.loads(f.read_text(encoding="utf-8")).get("layers", [])
            except (OSError, ValueError):
                continue
            layer = next((layer for layer in layers if layer.get("mediaType") == MODEL_LAYER), None)
            if not layer:
                continue
            blob = self.ollama_dir / "blobs" / layer["digest"].replace(":", "-")
            if not blob.is_file():
                continue
            label = (f"{name}:{tag}" if (host, ns) == ("registry.ollama.ai", "library")
                     else f"{ns}/{name}:{tag}" if host == "registry.ollama.ai" else f"{host}/{ns}/{name}:{tag}")
            out.append({"name": label, "size_bytes": blob.stat().st_size, "blob": str(blob)})
        return out

    @staticmethod
    def import_name(name: str) -> str:
        """File name an imported Ollama model gets in the models folder."""
        return re.sub(r"[^A-Za-z0-9._-]+", "-", name.replace(":", "-").replace("/", "--")) + ".gguf"

    @aio.dual_stream
    async def import_ollama(self, name: str, chunk: int = CHUNK):
        """Reuse an Ollama blob: hard link (instant) or a progress-reporting copy. Disk work runs off the loop."""
        if not _OLLAMA_NAME.match(name or "") or ".." in name:
            raise ValueError(f"invalid model name: {name!r}")
        src = next((m for m in await aio.run_blocking(self.ollama_models) if m["name"] == name), None)
        if not src:
            raise LookupError(f"{name} was not found in the Ollama model store ({self.ollama_dir})")
        dest = self.dir / self.import_name(name)
        await aio.run_blocking(self.dir.mkdir, parents=True, exist_ok=True)
        if dest.exists() and dest.stat().st_size == src["size_bytes"]:
            yield {"status": "success"}
            return
        await aio.run_blocking(lambda: dest.unlink(missing_ok=True))
        try:
            await aio.run_blocking(os.link, src["blob"], dest)   # same volume: instant, uses no extra disk space
        except OSError:
            part, done = dest.with_name(dest.name + ".part"), 0
            fin = await aio.run_blocking(open, src["blob"], "rb")
            fout = await aio.run_blocking(open, part, "wb")
            try:
                while True:
                    piece = await aio.run_blocking(fin.read, chunk)
                    if not piece:
                        break
                    await aio.run_blocking(fout.write, piece)
                    done += len(piece)
                    yield {"status": f"copying {dest.name}", "digest": dest.name, "total": src["size_bytes"], "completed": done}
            finally:                                              # also on cancel / early close: never leak handles
                await asyncio.shield(aio.run_blocking(fin.close))
                await asyncio.shield(aio.run_blocking(fout.close))
            await aio.run_blocking(os.replace, part, dest)
        yield {"status": "success"}

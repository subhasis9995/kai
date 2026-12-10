"""Resumable, verified file downloads and safe zip extraction (used for the llama.cpp runtime and GGUF models).

* URL allow-list (https + official prefixes) and a host allow-list for redirects (the CDNs behind GitHub / HF).
* HTTP Range resume into `<dest>.part`; atomic rename only after size + SHA-256 verify.
* Closing the generator (Cancel) keeps the `.part` file so the next attempt resumes.
* `safe_extract` refuses path traversal, absolute/drive paths and oversized archives before writing anything.
"""
import asyncio
import contextlib
import hashlib
import os
import shutil
import zipfile
from pathlib import Path, PurePosixPath, PureWindowsPath

import httpx

from . import aio, net

CDN_SUFFIXES = ("github.com", "githubusercontent.com", "huggingface.co", "hf.co")
CHUNK = 1024 * 1024


class DownloadError(Exception):
    pass


def check_url(url: str, allow: tuple):
    u = httpx.URL(url)
    if u.scheme != "https" or not any(url.startswith(p) for p in allow):
        raise ValueError(f"refusing to download from {url!r}: not an allowed https source")


def _host_ok(host: str) -> bool:
    return any(host == s or host.endswith("." + s) for s in CDN_SUFFIXES)


def _sha_of(path: Path, upto: int | None = None):
    h, left = hashlib.sha256(), upto
    with open(path, "rb") as f:
        while True:
            b = f.read(CHUNK if left is None else min(CHUNK, left))
            if not b:
                break
            h.update(b)
            if left is not None:
                left -= len(b)
                if left <= 0:
                    break
    return h


class _SyncStream:
    """TEMPORARY: lets a not-yet-migrated caller keep passing a sync httpx.Client; every blocking step hops threads."""

    def __init__(self, client: httpx.Client, url: str, headers: dict):
        self._cm, self._url, self._headers = client.stream("GET", url, headers=headers), url, headers
        self._it = None

    async def __aenter__(self):
        self._r = await aio.run_blocking(self._cm.__enter__)
        self.status_code, self.url, self.headers = self._r.status_code, self._r.url, self._r.headers
        return self

    async def __aexit__(self, *exc):
        await aio.run_blocking(self._cm.__exit__, *exc)

    async def aiter_bytes(self, chunk):
        it = self._r.iter_bytes(chunk)
        while True:
            piece = await aio.run_blocking(next, it, None)
            if piece is None:
                return
            yield piece


def _open_stream(client, url: str, headers: dict):
    if isinstance(client, httpx.Client):
        return _SyncStream(client, url, headers)
    return client.stream("GET", url, headers=headers)


def _write(f, hasher, piece: bytes) -> None:
    f.write(piece)
    hasher.update(piece)


@aio.dual_stream
async def download_file(client: httpx.AsyncClient | None, url: str, dest, sha256: str | None = None,
                        size: int | None = None, allow: tuple = (), chunk: int = CHUNK):
    """Async generator of Ollama-style progress events; ends with {'status': 'success'}. Closing/cancelling it keeps the
    `.part` file (resume). Disk work runs off the loop. `client=None` uses the shared net client."""
    check_url(url, allow)
    client = client or net.client()
    dest = Path(dest)
    part = dest.with_name(dest.name + ".part")
    name = dest.name
    await aio.run_blocking(dest.parent.mkdir, parents=True, exist_ok=True)

    if dest.exists() and (size is None or dest.stat().st_size == size) and (
            sha256 is None or (await aio.run_blocking(_sha_of, dest)).hexdigest() == sha256):
        yield {"status": "success"}
        return

    have = part.stat().st_size if part.exists() else 0
    if size is not None and shutil.disk_usage(dest.parent).free < (size - have) + 50 * 1024 * 1024:
        raise DownloadError(f"not enough disk space for {name} (need {(size - have) / 1e9:.1f} GB)")

    headers = {"Range": f"bytes={have}-"} if have else {}
    hasher = None
    try:
        async with _open_stream(client, url, headers) as r:
            if not _host_ok(r.url.host):
                raise DownloadError(f"redirected to an untrusted host: {r.url.host}")
            if r.status_code == 416:                       # stale/oversized part file: start over
                part.unlink(missing_ok=True)
                restart = True
            elif r.status_code not in (200, 206):
                raise DownloadError(f"download failed: HTTP {r.status_code} for {name}")
            else:
                restart = False
                resumed = r.status_code == 206 and have > 0
                if not resumed:
                    have = 0
                hasher = await aio.run_blocking(_sha_of, part, have) if resumed else hashlib.sha256()
                total = size or (have + int(r.headers.get("content-length", 0) or 0))
                done = have
                f = await aio.run_blocking(open, part, "ab" if resumed else "wb")
                try:
                    async for piece in r.aiter_bytes(chunk):
                        await aio.run_blocking(_write, f, hasher, piece)
                        done += len(piece)
                        yield {"status": f"downloading {name}", "digest": name, "total": total or done, "completed": done}
                finally:
                    with contextlib.suppress(OSError):
                        await asyncio.shield(aio.run_blocking(f.close))
        if restart:
            async for ev in download_file(client, url, dest, sha256, size, allow, chunk):
                yield ev
            return
    except httpx.TimeoutException as e:
        raise DownloadError(f"download timed out: {e}") from e
    except httpx.HTTPError as e:
        raise DownloadError(f"download failed: {e}") from e

    got = part.stat().st_size
    if size is not None and got != size:
        part.unlink(missing_ok=True)
        raise DownloadError(f"size mismatch for {name}: got {got} bytes, expected {size}")
    if sha256 and hasher.hexdigest() != sha256.lower():
        part.unlink(missing_ok=True)
        raise DownloadError(f"checksum mismatch for {name}: file was deleted")
    os.replace(part, dest)
    yield {"status": "success"}


def safe_extract(zip_path, dest_dir, max_bytes: int = 4 * 1024 ** 3) -> list[Path]:
    """Extract only after every member passes validation. Returns the extracted file paths."""
    dest_dir = Path(dest_dir)
    try:
        z = zipfile.ZipFile(zip_path)
    except zipfile.BadZipFile as e:
        raise DownloadError(f"not a valid zip file: {e}") from e
    with z:
        members = z.infolist()
        if sum(m.file_size for m in members) > max_bytes:
            raise DownloadError("archive is too large when extracted")
        base = dest_dir.resolve()
        targets = []
        for m in members:
            raw = m.filename
            win, posix = PureWindowsPath(raw), PurePosixPath(raw)
            parts = [p for p in raw.replace("\\", "/").split("/") if p not in ("", ".")]
            unsafe = (win.is_absolute() or posix.is_absolute() or bool(win.drive) or ".." in parts
                      or (m.external_attr >> 16) & 0o170000 == 0o120000)   # symlink
            target = (base / Path(*parts)).resolve() if parts else base
            if unsafe or (base != target and base not in target.parents):
                raise DownloadError(f"unsafe path in archive: {raw!r}")
            targets.append((m, target))
        out = []
        for m, target in targets:
            if m.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with z.open(m) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)
            out.append(target)
        return out

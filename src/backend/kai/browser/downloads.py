"""Browser downloads -> Documents (A-BR8): type sniffing, size cap, sha256, failure records (last 100).

Playwright delivers a `download` event; we only queue it (event handlers must stay tiny). `await process()` saves
each file, validates it, and reports accepted files and rejected outcomes. Disk work runs via `aio.run_blocking`."""
import hashlib
import inspect
import json
import logging
import re
import time
from pathlib import Path

from .. import aio

log = logging.getLogger("kai.browser.downloads")
MAX_BYTES = 10 * 1024 * 1024
MAGIC = {".pdf": b"%PDF-", ".png": b"\x89PNG", ".jpg": b"\xff\xd8\xff", ".jpeg": b"\xff\xd8\xff"}
TEXT_OK = {".csv", ".txt", ".tsv", ".json"}
FAIL_KEEP = 100


def safe_name(name: str) -> str:
    n = re.sub(r"[^A-Za-z0-9._ -]", "_", Path(name or "download").name).strip(" .")[:80]
    return n or "download"


def handle_download(mgr, s, d):
    s.pending_downloads = getattr(s, "pending_downloads", [])
    s.pending_downloads.append(d)


def _fail(mgr, name, code, msg):
    rec = {"name": name, "code": code, "message": msg, "ts": time.time()}
    p = mgr.downloads_dir / "failures.json"
    try:
        cur = json.loads(p.read_text()) if p.exists() else []
        p.write_text(json.dumps((cur + [rec])[-FAIL_KEEP:]))
    except (OSError, ValueError):
        log.debug("failure log write failed", exc_info=True)
    return rec


def failures(mgr) -> list[dict]:
    """Recorded rejections (small JSON file; async callers wrap in `aio.run_blocking`)."""
    p = mgr.downloads_dir / "failures.json"
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return []


def _validate(mgr, tmp: Path, name: str, ext: str, digest_dir: Path):
    """Blocking: check size + magic bytes of the saved temp file and move it to its content-addressed name.
    Returns (info-without-session, None) when accepted or (None, failure record)."""
    size = tmp.stat().st_size
    if size > MAX_BYTES:
        return None, _fail(mgr, name, "DOWNLOAD_TOO_LARGE", f"{size} bytes exceeds {MAX_BYTES}")
    data = tmp.read_bytes()
    if ext in MAGIC and not data[:8].startswith(MAGIC[ext]):
        return None, _fail(mgr, name, "UNSUPPORTED", "file content does not match its type")
    digest = hashlib.sha256(data).hexdigest()
    final = digest_dir / f"{digest[:16]}_{name}"
    tmp.replace(final)
    return {"name": name, "path": str(final), "size": size, "sha256": digest}, None


def _unlink(p: Path):
    try:
        p.unlink(missing_ok=True)
    except OSError:
        log.debug("temp cleanup failed", exc_info=True)


async def process(mgr, s) -> dict:
    """Returns {'files': [...], 'failures': [...]}. Never blocks the loop; a cancelled call removes its temp file."""
    await aio.run_blocking(lambda: mgr.downloads_dir.mkdir(parents=True, exist_ok=True))
    files, fails = [], []
    pending, s.pending_downloads = getattr(s, "pending_downloads", []), []
    for d in pending:
        name = safe_name(d.suggested_filename)
        ext = Path(name).suffix.lower()
        tmp = mgr.downloads_dir / f".part-{time.time_ns()}"
        try:
            if ext not in MAGIC and ext not in TEXT_OK:
                fails.append(await aio.run_blocking(_fail, mgr, name, "UNSUPPORTED", f"file type {ext or '(none)'} is not accepted"))
                await d.cancel()
                continue
            await d.save_as(str(tmp))
            info, bad = await aio.run_blocking(_validate, mgr, tmp, name, ext, mgr.downloads_dir)
            if bad:
                fails.append(bad)
                continue
            info["session"] = s.id
            files.append(info)
            if mgr.on_download:
                r = mgr.on_download(s.id, Path(info["path"]), info)
                if inspect.isawaitable(r):
                    await r
            mgr._audit("browser.download", s.id, meta={"bytes": info["size"], "ext": ext})
        except Exception as e:  # noqa: BLE001 - one bad download must not stop the rest
            log.warning("download %s failed", name, exc_info=True)
            fails.append(await aio.run_blocking(_fail, mgr, name, "INTERRUPTED", str(e)[:120]))
        finally:
            await aio.run_blocking(_unlink, tmp)
    return {"files": files, "failures": fails}

"""Session replay recorder (X-B6, X-B10): per browser run, CDP screencast frames (<= 2 fps, downscaled JPEG) plus an
action timeline, under `<browser root>/replays/<run_id>/`. Never uploaded.

Layout:  meta.json | frames.jsonl + frames/NNNNNN.jpg | timeline.jsonl
Privacy: typed text never reaches the timeline (only its length); frames are dropped while a `fill_secret` value may be
on screen (from `BrowserManager.mark_sensitive` until the next navigation). Missing capability is reported, never faked:
in attach mode (the user's own browser) there is no screencast, so only the timeline is recorded and `reason` says why."""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

from .. import aio
from ..errors import Conflict, NotFound, Validation

log = logging.getLogger("kai.browser.replay")
_RUN_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_FRAME = re.compile(r"^\d{6}\.jpg$")
QUIET_AFTER_SENSITIVE = 0.3  # seconds of frames ignored after a sensitive step ends


@dataclass
class _Rec:
    run_id: str
    sid: str
    dir: Path
    page: object = None
    cdp: object = None
    frames_ok: bool = False
    reason: str = ""
    last_frame: float = 0.0
    n: int = 0
    dropped: int = 0
    steps: int = 0
    closed: bool = False
    quiet_until: float = 0.0
    pending: str | None = None      # newest throttled frame (base64), flushed when the fps interval is up
    flush_scheduled: bool = False
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


def _append(path: Path, row: dict) -> None:
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")


def _scrub(args: dict | None) -> dict:
    out = {k: v for k, v in (args or {}).items() if k not in ("text", "value")}
    if isinstance((args or {}).get("text"), str):
        out["chars"] = len(args["text"])
    return out


class ReplayRecorder:
    def __init__(self, root, mgr, *, max_runs: int = 20, max_mb: int = 200, min_interval: float = 0.5,
                 quality: int = 50, max_width: int = 800, max_height: int = 500):
        self.root, self.mgr = Path(root), mgr
        self.max_runs, self.max_mb, self.min_interval = max_runs, max_mb, float(min_interval)
        self.quality, self.max_width, self.max_height = quality, max_width, max_height
        self._active: dict[str, _Rec] = {}
        self._tasks: set[asyncio.Task] = set()

    # ---- capability (X-B10) -----------------------------------------------------------------------------------------
    def probe(self, sid: str) -> tuple[bool, str]:
        s = self.mgr.sessions.get(sid)
        if s is None:
            return False, "no such browser session"
        if s.attached:
            return False, "CDP screencast is unavailable in attach mode (your own browser): timeline only"
        return True, ""

    # ---- lifecycle --------------------------------------------------------------------------------------------------
    @aio.dual
    async def start(self, run_id: str, sid: str) -> dict:
        d = self.root / run_id
        await aio.run_blocking(lambda: (d / "frames").mkdir(parents=True, exist_ok=True))
        rec = _Rec(run_id, sid, d)
        rec.n = len(await aio.run_blocking(self.frames, run_id))
        ok, reason = self.probe(sid)
        if ok:
            try:
                await self._attach(rec)
            except Exception as e:  # noqa: BLE001 - e.g. a Chromium build without screencast: degrade, don't fail the run
                ok, reason = False, f"screencast failed to start: {str(e).splitlines()[0][:120]}"
        rec.frames_ok, rec.reason = ok, reason
        self._active[run_id] = rec
        await aio.run_blocking(_append, d / "meta.jsonl", {"t": time.time(), "event": "start", "session": sid,
                                                            "frames": ok, "reason": reason})
        return {"frames": ok, "reason": reason}

    async def _attach(self, rec: _Rec) -> None:
        s = self.mgr.sessions[rec.sid]
        rec.page = s.page
        rec.cdp = await s.ctx.new_cdp_session(s.page)
        rec.cdp.on("Page.screencastFrame", lambda p: self._spawn(self._frame(rec, p)))
        await rec.cdp.send("Page.startScreencast", {"format": "jpeg", "quality": self.quality, "maxWidth": self.max_width,
                                                     "maxHeight": self.max_height, "everyNthFrame": 1})

    async def _detach(self, rec: _Rec) -> None:
        cdp, rec.cdp = rec.cdp, None
        if cdp is None:
            return
        try:
            await cdp.send("Page.stopScreencast")
            await cdp.detach()
        except Exception:  # noqa: BLE001 - page/context already gone
            log.debug("screencast detach failed", exc_info=True)

    def _spawn(self, coro) -> None:
        t = asyncio.get_running_loop().create_task(coro)
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)

    async def _frame(self, rec: _Rec, params: dict) -> None:
        cdp = rec.cdp
        try:
            if cdp is not None:
                await cdp.send("Page.screencastFrameAck", {"sessionId": params["sessionId"]})  # no ack, no more frames
        except Exception:  # noqa: BLE001
            return
        if rec.closed:
            return
        if time.monotonic() < rec.quiet_until:
            rec.dropped += 1
            return
        s = self.mgr.sessions.get(rec.sid)
        if s is not None and s.sensitive is not None:
            if s.nav_count == s.sensitive:
                rec.dropped += 1
                return
            s.sensitive = None  # navigated away: whatever the secret was typed into is gone
            rec.dropped += 1
            rec.quiet_until = time.monotonic() + QUIET_AFTER_SENSITIVE  # in-flight frames may still show the old page
            await asyncio.sleep(QUIET_AFTER_SENSITIVE)
            await self._capture(rec)  # a static page sends no further frame by itself: take a fresh one
            return
        now = time.time()
        wait = self.min_interval - (now - rec.last_frame)
        if wait > 0:
            # over the fps cap: keep only the newest, and write it once the interval is up - otherwise a page that goes
            # static right after a burst would never have its final state recorded
            rec.pending = params["data"]
            if not rec.flush_scheduled:
                rec.flush_scheduled = True
                self._spawn(self._flush(rec, wait))
            return
        await self._store(rec, params["data"])

    async def _flush(self, rec: _Rec, delay: float) -> None:
        await asyncio.sleep(delay)
        rec.flush_scheduled = False
        data, rec.pending = rec.pending, None
        s = self.mgr.sessions.get(rec.sid)
        if data is None or rec.closed or time.monotonic() < rec.quiet_until:
            return
        if s is not None and s.sensitive is not None and s.nav_count == s.sensitive:
            rec.dropped += 1
            return
        await self._store(rec, data)

    async def _store(self, rec: _Rec, b64: str) -> None:
        async with rec.lock:
            now = time.time()
            rec.last_frame = now
            rec.pending = None
            rec.n += 1
            name = f"{rec.n:06d}.jpg"
            url = rec.page.url if rec.page is not None else ""
            await aio.run_blocking(self._write_frame, rec.dir, name, base64.b64decode(b64),
                                   {"i": rec.n, "t": now, "file": name, "url": url})

    async def _capture(self, rec: _Rec) -> None:
        """One fresh downscaled JPEG straight from CDP (bypasses the fps throttle: it is the first frame after a gap)."""
        if rec.cdp is None or rec.closed or rec.page is None:
            return
        vp = rec.page.viewport_size or {"width": 1280, "height": 800}
        scale = min(1.0, self.max_width / vp["width"], self.max_height / vp["height"])
        try:
            shot = await rec.cdp.send("Page.captureScreenshot", {
                "format": "jpeg", "quality": self.quality,
                "clip": {"x": 0, "y": 0, "width": vp["width"], "height": vp["height"], "scale": scale}})
        except Exception:  # noqa: BLE001 - page closed meanwhile
            return
        await self._store(rec, shot["data"])

    @staticmethod
    def _write_frame(d: Path, name: str, data: bytes, row: dict) -> None:
        (d / "frames" / name).write_bytes(data)
        _append(d / "frames.jsonl", row)

    @aio.dual
    async def event(self, run_id: str, ev: dict) -> None:
        """One timeline row per tool step. `frame` is the index of the newest frame, so the UI can jump to the step."""
        rec = self._active.get(run_id)
        if rec is None:
            return
        s = self.mgr.sessions.get(rec.sid)
        if s is not None and rec.frames_ok and s.page is not rec.page:  # popup / tab switch: follow the active tab
            await self._detach(rec)
            try:
                await self._attach(rec)
            except Exception:  # noqa: BLE001
                rec.frames_ok, rec.reason = False, "screencast could not follow the active tab"
        rec.steps += 1
        try:
            url = s.page.url if s is not None else ""
        except Exception:  # noqa: BLE001
            url = ""
        row = {"t": time.time(), "step": ev.get("step"), "tool": ev.get("tool"), "status": ev.get("status"),
               "code": ev.get("code"), "target": ev.get("target"), "url": url, "frame": rec.n,
               "args": _scrub(ev.get("args"))}
        await aio.run_blocking(_append, rec.dir / "timeline.jsonl", row)

    @aio.dual
    async def stop(self, run_id: str) -> dict:
        rec = self._active.pop(run_id, None)
        if rec is None:
            return {"frames": 0, "frames_dropped": 0, "steps": 0}
        rec.closed = True
        await self._detach(rec)
        summary = {"frames": rec.n, "frames_dropped": rec.dropped, "steps": rec.steps, "reason": rec.reason}
        await aio.run_blocking(_append, rec.dir / "meta.jsonl", {"t": time.time(), "event": "stop", **summary})
        await aio.run_blocking(self.purge)
        return summary

    # ---- reading (used by the replay API, PX-25) -------------------------------------------------------------------
    def _rows(self, run_id: str, name: str) -> list[dict]:
        p = self.root / run_id / name
        if not p.exists():
            return []
        return [json.loads(ln) for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()]

    def frames(self, run_id: str) -> list[dict]:
        return self._rows(run_id, "frames.jsonl")

    def timeline(self, run_id: str) -> list[dict]:
        return self._rows(run_id, "timeline.jsonl")

    # ---- API helpers (PX-25): every id and file name from a URL is validated before it touches the disk ----------------
    def _dir(self, run_id: str) -> Path:
        if not _RUN_ID.match(run_id or ""):
            raise Validation("bad run id")
        d = self.root / run_id
        if not d.is_dir():
            raise NotFound(f"no replay for run {run_id}")
        return d

    def view(self, run_id: str) -> dict:
        self._dir(run_id)
        return {"run_id": run_id, "recording": run_id in self._active, "frames": self.frames(run_id),
                "timeline": self.timeline(run_id)}

    def frame_path(self, run_id: str, name: str) -> Path:
        d = self._dir(run_id)
        if not _FRAME.match(name or ""):
            raise Validation("bad frame name")
        p = d / "frames" / name
        if not p.is_file():
            raise NotFound("no such frame")
        return p

    def delete(self, run_id: str) -> None:
        d = self._dir(run_id)
        if run_id in self._active:
            raise Conflict("this run is still being recorded", "Delete the replay after the run ends")
        shutil.rmtree(d)

    # ---- retention --------------------------------------------------------------------------------------------------
    @staticmethod
    def _size(d: Path) -> int:
        return sum(f.stat().st_size for f in d.rglob("*") if f.is_file())

    def purge(self) -> list[str]:
        """Oldest runs first: beyond `max_runs`, then until the total is under `max_mb`. A run still recording stays."""
        if not self.root.exists():
            return []
        runs = sorted((p for p in self.root.iterdir() if p.is_dir() and p.name not in self._active),
                      key=lambda p: p.stat().st_mtime, reverse=True)
        removed: list[str] = []
        keep = runs[: max(0, self.max_runs - len(self._active))]
        for p in runs[len(keep):]:
            shutil.rmtree(p, ignore_errors=True)
            removed.append(p.name)
        budget = self.max_mb * 1_000_000
        live = sum(self._size(self.root / r) for r in self._active if (self.root / r).exists())
        total = live + sum(self._size(p) for p in keep)
        for p in reversed(keep):  # oldest of the kept first
            if total <= budget:
                break
            total -= self._size(p)
            shutil.rmtree(p, ignore_errors=True)
            removed.append(p.name)
        return removed

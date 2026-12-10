"""PX-24 / X-B6, X-B10: replay recorder - CDP screencast frames (<= 2 fps JPEG), action timeline, retention, secret frames
dropped, honest degraded mode."""
import json
import os
import time

import pytest

from kai.browser.fixtures import FixtureSite
from kai.browser.manager import BrowserManager
from kai.browser.replay import ReplayRecorder

pytest.importorskip("playwright.async_api")


@pytest.fixture(scope="module")
def site():
    s = FixtureSite().start()
    yield s
    s.stop()


@pytest.fixture
def mgr(tmp_path, site):
    m = BrowserManager(tmp_path / "b", allow_hosts=["127.0.0.1"])
    try:
        m.close(m.open(site.base + "/")["id"])
    except Exception as e:  # noqa: BLE001
        m.close_all()
        pytest.skip(f"no usable browser: {e}")
    yield m
    m.close_all()


def read_jsonl(p):
    return [json.loads(ln) for ln in p.read_text().splitlines() if ln.strip()]


def wait_frames(rec, rid, n, seconds=6):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if len(rec.frames(rid)) >= n:
            return True
        time.sleep(0.1)
    return False


def test_records_jpeg_frames_throttled_and_a_timeline(mgr, site, tmp_path):
    rec = ReplayRecorder(mgr.root / "replays", mgr, min_interval=0.5)
    sid = mgr.open(site.base + "/")["id"]
    info = rec.start("run1", sid)
    assert info["frames"] is True
    for path in ("/price", "/form", "/login"):
        time.sleep(0.7)
        mgr.navigate(sid, site.base + path)
        rec.event("run1", {"step": 1, "tool": "browser_open", "status": "ok", "code": None,
                           "args": {"url": site.base + path}, "target": {"role": "link", "name": "x"}})
    assert wait_frames(rec, "run1", 2)
    summary = rec.stop("run1")
    d = mgr.root / "replays" / "run1"
    frames = read_jsonl(d / "frames.jsonl")
    assert summary["frames"] == len(frames) >= 2
    assert all((d / "frames" / f["file"]).read_bytes()[:2] == b"\xff\xd8" for f in frames)  # JPEG
    gaps = [b["t"] - a["t"] for a, b in zip(frames, frames[1:], strict=False)]
    assert all(g >= 0.45 for g in gaps)  # <= 2 fps
    tl = read_jsonl(d / "timeline.jsonl")
    assert [e["tool"] for e in tl] == ["browser_open"] * 3
    assert all({"t", "step", "tool", "status", "url", "frame", "target"} <= e.keys() for e in tl)
    assert tl[-1]["url"].endswith("/login") and tl[-1]["frame"] >= tl[0]["frame"]


def test_timeline_never_stores_typed_text(mgr, site):
    rec = ReplayRecorder(mgr.root / "replays", mgr)
    sid = mgr.open(site.base + "/form")["id"]
    rec.start("r2", sid)
    rec.event("r2", {"step": 1, "tool": "browser_type", "status": "ok", "args": {"ref": "e1", "text": "CANARY-SECRET"}})
    rec.stop("r2")
    raw = (mgr.root / "replays" / "r2" / "timeline.jsonl").read_text()
    assert "CANARY-SECRET" not in raw and '"chars": 13' in raw


def test_frames_are_dropped_while_a_secret_is_on_screen_and_resume_after_navigation(mgr, site):
    rec = ReplayRecorder(mgr.root / "replays", mgr, min_interval=0.2)
    sid = mgr.open(site.base + "/scroll")["id"]
    rec.start("r3", sid)
    assert wait_frames(rec, "r3", 1)
    before = len(rec.frames("r3"))
    mgr.mark_sensitive(sid)  # what browser_fill_secret does before typing
    mgr.navigate(sid, site.base + "/price")  # a navigation clears the sensitive state
    assert wait_frames(rec, "r3", before + 1)  # recording resumed
    mgr.navigate(sid, site.base + "/scroll")
    assert wait_frames(rec, "r3", before + 2)
    mid = len(rec.frames("r3"))
    mgr.mark_sensitive(sid)
    for _ in range(3):
        mgr.scroll(sid, 400)  # repaints, but a secret may be on screen
        time.sleep(0.4)
    assert len(rec.frames("r3")) == mid
    assert rec.stop("r3")["frames_dropped"] >= 1


def test_attach_mode_degrades_honestly_but_still_records_the_timeline(mgr, site):
    rec = ReplayRecorder(mgr.root / "replays", mgr)
    sid = mgr.open(site.base + "/")["id"]
    mgr.sessions[sid].attached = True  # the user's own browser: no screencast
    ok, reason = rec.probe(sid)
    assert ok is False and "attach" in reason.lower()
    info = rec.start("r4", sid)
    assert info["frames"] is False and info["reason"] == reason
    rec.event("r4", {"step": 1, "tool": "browser_read", "status": "ok"})
    rec.stop("r4")
    d = mgr.root / "replays" / "r4"
    assert not (d / "frames").exists() or not list((d / "frames").iterdir())
    assert len(read_jsonl(d / "timeline.jsonl")) == 1
    mgr.sessions[sid].attached = False


def test_retention_purges_oldest_runs_by_count_and_size_but_never_the_active_one(tmp_path, mgr):
    root = mgr.root / "replays"
    rec = ReplayRecorder(root, mgr, max_runs=3, max_mb=1)
    for i in range(5):
        d = root / f"old{i}"
        (d / "frames").mkdir(parents=True)
        (d / "frames" / "0.jpg").write_bytes(b"x" * 400_000)
        os.utime(d, (1000 + i, 1000 + i))
    rec._active["live"] = object()
    (root / "live").mkdir()
    removed = rec.purge()
    left = sorted(p.name for p in root.iterdir())
    assert "live" in left and "old4" in left and "old0" not in left and len(removed) >= 3
    assert sum(f.stat().st_size for f in root.rglob("*") if f.is_file()) <= 1_000_000


def test_saved_profile_pruning_never_touches_the_replays_dir(mgr, site):
    (mgr.root / "replays" / "keep").mkdir(parents=True)
    mgr.max_saved = 1
    for _ in range(3):
        mgr.close(mgr.open(site.base + "/")["id"])
    assert (mgr.root / "replays" / "keep").exists()


def test_a_browser_run_is_recorded_end_to_end(tmp_path, site):
    from tests.test_browser_runs import J, make, skip_if_no_browser
    b = make(tmp_path, [J("browser_open", {"url": site.base + "/price"}), J("browser_read"), J(final="done")], site)
    try:
        skip_if_no_browser(b)
        run = b.runs.start("what is the price?")
        d = tmp_path / "br" / "replays" / run["id"]
        tl = read_jsonl(d / "timeline.jsonl")
        assert [e["tool"] for e in tl] == ["browser_open", "browser_read"]
        assert tl[1]["url"].endswith("/price")
        meta = read_jsonl(d / "meta.jsonl")
        assert meta[0]["event"] == "start" and meta[-1]["event"] == "stop" and meta[-1]["steps"] == 2
        assert run["id"] not in b.replay._active  # stopped when the run ended
    finally:
        b.manager.close_all()

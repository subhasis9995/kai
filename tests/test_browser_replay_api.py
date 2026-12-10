"""PX-25 / X-B6: replay API - metadata + timeline, frame images, delete, path safety."""
import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kai.browser.replay import ReplayRecorder
from kai.browser_api import make_browser_api
from kai.errors import install_handlers

JPEG = b"\xff\xd8\xff\xe0fakejpeg"


class Audit:
    def __init__(self):
        self.rows = []

    def record(self, *a, **k):
        self.rows.append((a, k))


@pytest.fixture
def env(tmp_path):
    rec = ReplayRecorder(tmp_path / "replays", SimpleNamespace(sessions={}))
    d = tmp_path / "replays" / "run1"
    (d / "frames").mkdir(parents=True)
    (d / "frames" / "000001.jpg").write_bytes(JPEG)
    (d / "frames.jsonl").write_text(json.dumps({"i": 1, "t": 1.0, "file": "000001.jpg", "url": "http://x/"}) + "\n")
    (d / "timeline.jsonl").write_text(json.dumps({"t": 1.0, "step": 1, "tool": "browser_open", "status": "ok", "frame": 1}) + "\n")
    audit = Audit()
    b = SimpleNamespace(manager=None, runs=None, gate=None, recipes=None, replayer=None, replay=rec)
    app = FastAPI()
    install_handlers(app)
    app.include_router(make_browser_api(b, audit))
    return TestClient(app), rec, d, audit


def test_replay_returns_frames_and_timeline(env):
    c, *_ = env
    r = c.get("/api/browser/runs/run1/replay").json()
    assert r["run_id"] == "run1" and r["frames"][0]["file"] == "000001.jpg" and r["timeline"][0]["tool"] == "browser_open"
    assert r["recording"] is False


def test_frame_image_is_served_as_jpeg_without_caching(env):
    c, *_ = env
    r = c.get("/api/browser/runs/run1/replay/frames/000001.jpg")
    assert r.status_code == 200 and r.content == JPEG and r.headers["content-type"] == "image/jpeg"
    assert "no-store" in r.headers["cache-control"]


def test_unknown_run_or_frame_is_404(env):
    c, *_ = env
    assert c.get("/api/browser/runs/nope/replay").status_code == 404
    assert c.get("/api/browser/runs/run1/replay/frames/000009.jpg").status_code == 404


@pytest.mark.parametrize("bad", ["..", "%2e%2e", "a%2Fb", "x" * 90])
def test_run_ids_and_frame_names_cannot_escape_the_replay_dir(env, bad):
    c, *_ = env
    assert c.get(f"/api/browser/runs/{bad}/replay").status_code in (400, 404, 422)
    if bad != "..":  # an HTTP client collapses `/frames/..` into `/replay` before it is sent
        assert c.get(f"/api/browser/runs/run1/replay/frames/{bad}").status_code in (400, 404, 422)
    assert c.get("/api/browser/runs/run1/replay/frames/..%2Ftimeline.jsonl").status_code in (400, 404, 422)


def test_delete_removes_the_replay_and_is_audited(env):
    c, rec, d, audit = env
    r = c.delete("/api/browser/runs/run1/replay")
    assert r.status_code == 200 and not d.exists()
    assert any(a[1] == "browser.replay.delete" for a, _ in audit.rows)
    assert c.delete("/api/browser/runs/run1/replay").status_code == 404


def test_cannot_delete_a_replay_that_is_still_recording(env):
    c, rec, d, _ = env
    rec._active["run1"] = object()
    assert c.delete("/api/browser/runs/run1/replay").status_code == 409
    assert d.exists()
    assert c.get("/api/browser/runs/run1/replay").json()["recording"] is True


def test_recorder_rejects_traversal_names_directly(env):
    from kai.errors import Validation
    _, rec, *_ = env
    for bad in ("..", "../x", "a/b", "000001.jpg/..", "x.jpg"):
        with pytest.raises(Validation):
            rec.frame_path("run1", bad)
    for bad in ("..", "../x", "a/b", ""):
        with pytest.raises(Validation):
            rec.view(bad)

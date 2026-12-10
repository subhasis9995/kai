"""PBD-07 / BD-T3: build jobs on the work board (rows, statuses, progress, controls)."""
from __future__ import annotations

import pytest
from tests.test_build_api import env  # noqa: F401

from kai.work import WorkBoard, build_progress, build_rows


def job(svc, status, phase="prd", **flags):
    jid = svc.store.create_job("A tiny todo command line tool", workspace="C:/p", session="s1")
    svc.store.set_phase(jid, phase, step="Writing the prd")
    svc.store.move(jid, status)
    if flags:
        svc.store.set_flags(jid, **flags)
    return svc.get(jid)


@pytest.mark.parametrize("status,board,resume,pause", [
    ("queued", "running", False, True), ("running", "running", False, True), ("awaiting_approval", "waiting", True, False),
    ("paused", "waiting", True, False), ("blocked", "failed", True, False), ("failed", "failed", True, False),
    ("interrupted", "failed", True, False), ("done", "done", False, False), ("cancelled", "cancelled", False, False),
])
def test_status_words_map_to_the_board_vocabulary(env, status, board, resume, pause):  # noqa: F811
    svc, *_ = env
    job(svc, status)
    r = build_rows(svc)[0]
    assert r["status"] == board and r["source"] == "build" and r["kind"] == "build"
    assert r["link"] == f"/build/{r['id']}" and r["session"] == "s1" and r["title"].startswith("Build: ")
    assert bool(r.get("resume")) is resume and bool(r.get("pause")) is pause
    assert r["cancel"] is (status in ("queued", "running", "awaiting_approval", "paused"))


def test_waiting_rows_say_what_the_button_does(env):  # noqa: F811
    svc, *_ = env
    job(svc, "awaiting_approval")
    job(svc, "blocked")
    labels = {r["status"]: r["resume_label"] for r in build_rows(svc)}
    assert labels == {"waiting": "Approve", "failed": "Resume"}


def test_a_stop_reason_and_cost_are_on_the_row(env):  # noqa: F811
    svc, *_ = env
    j = job(svc, "blocked")
    svc.store.move(j["id"], "blocked", error="Story 1.2 stalled")
    svc.store.add_cost(j["id"], 1.5)
    r = build_rows(svc)[0]
    assert r["error"] == "Story 1.2 stalled" and r["cost"] == pytest.approx(1.5)


def test_progress_follows_phases_then_stories(env):  # noqa: F811
    svc, *_ = env
    assert build_progress({"status": "done", "phase": "deliver", "flags": {}}) == 1.0
    early = build_progress({"status": "running", "phase": "brief", "flags": {"done": ["bootstrap"]}})
    mid = build_progress({"status": "running", "phase": "architecture", "flags": {"done": ["bootstrap", "brief", "prd"]}})
    assert 0 < early < mid < 0.45
    half = build_progress({"status": "running", "phase": "build", "flags": {"done": ["bootstrap", "brief", "prd", "architecture", "stories"], "stories": {"done": 1, "total": 2}}})
    full = build_progress({"status": "running", "phase": "build", "flags": {"done": ["bootstrap", "brief", "prd", "architecture", "stories"], "stories": {"done": 2, "total": 2}}})
    assert mid < half < full < 1.0
    assert 0.0 <= build_progress({"status": "running", "phase": "build", "flags": {"stories": {"done": 0, "total": 0}}}) < 1.0


def test_the_plan_lists_the_phases_with_their_state(env):  # noqa: F811
    svc, *_ = env
    job(svc, "running", phase="architecture", done=["bootstrap", "brief", "prd"], ux=False)
    r = [x for x in build_rows(svc)][0]
    assert r["plan"] == ["Set up", "Brief", "PRD", "Architecture", "Stories", "Build", "Verify", "Deliver"]
    assert [r["plan_status"][p] for p in r["plan"]] == ["done", "done", "done", "running", "todo", "todo", "todo", "todo"]
    job(svc, "running", phase="ux", done=["bootstrap", "brief", "prd"], ux=True)
    assert any("UX" in r["plan"] for r in build_rows(svc))


def test_a_broken_service_never_hides_other_rows():
    class Broken:
        def list(self, n):
            raise RuntimeError("db gone")
    assert build_rows(Broken()) == []


async def test_the_board_controls_approve_and_cancel_through_the_service(env):  # noqa: F811
    from kai.work import build_work_controls
    svc, c, fake, tree, root = env
    jid = await svc.start("A tiny todo command line tool", svc.default_workspace("todo"), session="s1")
    await svc.wait(jid)                                       # waits at the PRD gate
    cancel, resume, pause = build_work_controls(svc)
    await resume(jid)                                         # "Approve" at a gate
    await svc.wait(jid)
    assert svc.get(jid)["flags"]["gate"] == "architecture"
    await cancel(jid)
    assert svc.get(jid)["status"] == "cancelled"


async def test_the_board_lists_build_jobs(env):  # noqa: F811
    svc, *_ = env
    board = WorkBoard()
    board.register("build", lambda: build_rows(svc))
    job(svc, "running")
    assert board.sources() == ["build"] and board.snapshot()

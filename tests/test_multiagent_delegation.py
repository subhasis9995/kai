"""Multi-agent write delegation with isolated, seeded scratchpads and one merged change set (RT-07, PRT-11, PRF-42)."""
import asyncio

import pytest

from kai.multiagent_delegation import APPLY_TOOL, MultiAgentDelegator, apply_changes, review_call
from kai.orchestrator_barrier import CANCELLED, BarrierManager
from kai.store import Store

pytestmark = [pytest.mark.fast, pytest.mark.integration]


def _setup(tmp_path, **kw):
    bm = BarrierManager(Store(tmp_path / "kai.db"))
    ws = tmp_path / "workspace"
    ws.mkdir()
    return bm, ws, MultiAgentDelegator(bm, scratch_root=tmp_path / "scratch", **kw)


async def test_write_delegation_flow_and_one_review_call(tmp_path):
    bm, ws, delegator = _setup(tmp_path)
    (ws / "module_a.py").write_text("x = 1\n", encoding="utf-8")
    (ws / "module_b.py").write_text("y = 1\n", encoding="utf-8")
    (ws / "old.py").write_text("z = 1\n", encoding="utf-8")

    async def runner(subtask, pad):
        await asyncio.sleep(0.01)
        if subtask["id"] == "sub_a":
            assert pad.read_file("module_a.py") == "x = 1\n"        # seeded from the baseline
            pad.write_file("module_a.py", "x = 2\n")
            pad.delete_file("old.py")
        else:
            pad.write_file("module_b.py", "y = 2\n")
        return {"summary": subtask["id"]}

    res = await delegator.delegate_subtasks("run_1", [{"id": "sub_a"}, {"id": "sub_b"}], runner, baseline_dir=ws)
    assert res["barrier_status"] == "completed"
    assert set(res["subtask_results"]) == {"sub_a", "sub_b"}
    diff = res["combined_diff"]
    assert "+x = 2" in diff and "+y = 2" in diff and "-z = 1" in diff   # the deletion is in the diff
    assert res["changes"] == {"module_a.py": ["sub_a"], "module_b.py": ["sub_b"], "old.py": ["sub_a"]}
    assert res["files"] == {"module_a.py": "x = 2\n", "module_b.py": "y = 2\n", "old.py": None}
    assert not res["has_conflicts"]
    assert (ws / "module_a.py").read_text(encoding="utf-8") == "x = 1\n"   # the workspace is never written directly
    assert (ws / "old.py").exists()

    tool, args = review_call(res, workspace=ws, summary="two edits")
    assert tool == APPLY_TOOL and args["diff"] == diff and args["files"] == res["files"]
    apply_changes(**args)                                              # what the approved review runs
    assert (ws / "module_a.py").read_text(encoding="utf-8") == "x = 2\n"
    assert not (ws / "old.py").exists()


async def test_conflicts_are_judged_by_content(tmp_path):
    bm, ws, delegator = _setup(tmp_path)
    (ws / "shared.py").write_text("v = 0\n", encoding="utf-8")
    (ws / "same.py").write_text("s = 0\n", encoding="utf-8")

    async def runner(subtask, pad):
        pad.write_file("shared.py", "v = 1\n" if subtask["id"] == "alpha" else "v = 2\n")
        pad.write_file("same.py", "s = 9\n")                          # both agree: not a conflict
        return {"done": True}

    res = await delegator.delegate_subtasks("run_c", [{"id": "alpha"}, {"id": "beta"}], runner, baseline_dir=ws)
    assert res["has_conflicts"] and set(res["conflicts"]) == {"shared.py"}
    assert res["conflicts"]["shared.py"] == ["alpha", "beta"]
    assert res["files"] == {"same.py": "s = 9\n"}
    with pytest.raises(ValueError):
        review_call(res, workspace=ws)


async def test_untouched_seeded_files_are_not_conflicts(tmp_path):
    bm, ws, delegator = _setup(tmp_path)
    (ws / "a.py").write_text("a\n", encoding="utf-8")

    async def runner(subtask, pad):
        return {}

    res = await delegator.delegate_subtasks("run_n", [{"id": "s1"}, {"id": "s2"}], runner, baseline_dir=ws)
    assert res["changes"] == {} and not res["has_conflicts"]


async def test_failed_subtask_is_a_barrier_result(tmp_path):
    bm, ws, delegator = _setup(tmp_path)

    async def runner(subtask, pad):
        if subtask["id"] == "bad":
            raise RuntimeError("boom")
        pad.write_file("ok.txt", "ok\n")

    res = await delegator.delegate_subtasks("run_f", [{"id": "good"}, {"id": "bad"}], runner)
    assert res["barrier_status"] == "completed_partial"
    assert res["subtask_results"]["bad"]["success"] is False


async def test_max_parallel_bounds_concurrency(tmp_path):
    bm, ws, delegator = _setup(tmp_path, max_parallel=2)
    live, peak = 0, 0

    async def runner(subtask, pad):
        nonlocal live, peak
        live += 1
        peak = max(peak, live)
        await asyncio.sleep(0.02)
        live -= 1

    await delegator.delegate_subtasks("run_p", [{"id": f"s{i}"} for i in range(6)], runner)
    assert peak == 2


async def test_cancellation_propagates_and_cancels_the_barrier(tmp_path):
    bm, ws, delegator = _setup(tmp_path)
    started = asyncio.Event()

    async def runner(subtask, pad):
        started.set()
        await asyncio.sleep(30)

    task = asyncio.create_task(delegator.delegate_subtasks("run_x", [{"id": "a"}, {"id": "b"}], runner))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    (b,) = await bm.for_run("run_x")
    assert b["status"] == CANCELLED


def test_apply_changes_stays_inside_the_workspace(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    with pytest.raises(ValueError):
        apply_changes(str(ws), {"../escape.txt": "x"})
    assert not (tmp_path / "escape.txt").exists()

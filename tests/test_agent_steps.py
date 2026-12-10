"""Tests for the event-sourced agent_steps log in the main Store (RT-05, PRT-06, PRF-40)."""
import pytest

from kai.agent_steps import AWAITING, COMPLETED, DENIED, FAILED, AgentStepStore, status_for
from kai.store import Store

pytestmark = pytest.mark.fast


def _store(tmp_path):
    return AgentStepStore(Store(tmp_path / "kai.db"))


async def test_agent_steps_record_and_read(tmp_path):
    steps = _store(tmp_path)
    assert await steps.latest("run_123") is None
    assert await steps.last_index("run_123") == 0

    await steps.record("run_123", 1, {"tool": "web_search", "args": {"q": "python"}}, COMPLETED, {"observation": "10 results"})
    latest = await steps.latest("run_123")
    assert latest["step_index"] == 1 and latest["status"] == COMPLETED
    assert latest["action"]["tool"] == "web_search"
    assert latest["result"]["observation"] == "10 results"
    assert latest["review_id"] is None

    await steps.record("run_123", 2, {"tool": "file_write", "args": {"path": "a.txt"}}, AWAITING, review_id="rev_1")
    assert (await steps.awaiting("run_123"))["step_index"] == 2
    assert (await steps.by_review("rev_1"))["step_index"] == 2
    assert [s["step_index"] for s in await steps.steps("run_123")] == [1, 2]
    assert await steps.last_index("run_123") == 2


async def test_agent_steps_live_in_the_main_store(tmp_path):
    st = Store(tmp_path / "kai.db")
    steps = AgentStepStore(st)
    await steps.record("r", 1, {"tool": "a"}, COMPLETED)
    rows = st.conn.execute("select run_id, step_index, review_id from agent_steps").fetchall()
    assert [tuple(r) for r in rows] == [("r", 1, None)]
    assert not list(tmp_path.glob("**/agent_steps.db"))


async def test_unique_run_step_index(tmp_path):
    steps = _store(tmp_path)
    await steps.record("run_1", 1, {"tool": "a"}, COMPLETED)
    with pytest.raises(Exception):   # UNIQUE(run_id, step_index)
        await steps.record("run_1", 1, {"tool": "b"}, COMPLETED)


async def test_also_runs_in_the_same_transaction(tmp_path):
    st = Store(tmp_path / "kai.db")
    steps = AgentStepStore(st)
    st.conn.executescript("create table side(x integer)")

    def boom(conn):
        conn.execute("insert into side values(1)")
        raise RuntimeError("run update failed")
    with pytest.raises(RuntimeError):
        await steps.record("r", 1, {"tool": "a"}, COMPLETED, also=boom)
    assert await steps.latest("r") is None   # rolled back together
    assert st.conn.execute("select count(*) from side").fetchall()[0][0] == 0


async def test_finish_only_closes_an_awaiting_step(tmp_path):
    steps = _store(tmp_path)
    sid = await steps.record("r", 1, {"tool": "pay"}, AWAITING, review_id="rv")
    await steps.finish(sid, COMPLETED, {"observation": "paid", "approved": True})
    assert (await steps.latest("r"))["status"] == COMPLETED
    with pytest.raises(ValueError):   # a second resume can never rewrite a final step
        await steps.finish(sid, DENIED)
    with pytest.raises(ValueError):
        await steps.record("r", 2, {"tool": "x"}, "running")


def test_status_mapping():
    assert status_for("ok") == COMPLETED
    assert status_for("review") == AWAITING
    assert status_for("denied") == DENIED
    assert status_for("error") == FAILED
    assert status_for("uncertain") == FAILED

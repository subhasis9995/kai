"""PX-04..PX-09 / X-D1..X-D7: general Claude Code delegate - jobs, roots, command, run, budget, resume (fake CLI)."""
import asyncio
import json
import os
import sys

import pytest

from kai.aio import ProcResult
from kai.config import Config
from kai.delegate import Delegate, build_cmd, parse_line
from kai.errors import BudgetStop, Conflict, NotFound, PolicyDenied, Validation
from kai.store import Store
from kai.usage import Ledger


class FakeBus:
    def __init__(self):
        self.events = []

    def publish(self, type_, data):
        self.events.append((type_, data))


def ev(**kw):
    return json.dumps(kw)


def ok_stream(text="all done", sid="sess-1", cost=0.0123, usage=None):
    return [
        ev(type="system", subtype="init", session_id=sid),
        ev(type="stream_event", event={"type": "content_block_delta", "delta": {"type": "text_delta", "text": "work "}}),
        ev(type="result", subtype="success", is_error=False, result=text, session_id=sid, total_cost_usd=cost,
           usage=usage or {"input_tokens": 100, "output_tokens": 40, "cache_read_input_tokens": 10}),
    ]


class FakeRun:
    """Stands in for the streaming subprocess: replays lines into on_line, returns a ProcResult."""

    def __init__(self, lines=None, rc=0, stderr="", raises=None, gate=None):
        self.lines, self.rc, self.stderr, self.raises, self.gate = (ok_stream() if lines is None else lines), rc, stderr, raises, gate
        self.calls = []

    async def __call__(self, cmd, *, idle_timeout, on_line, env=None, cwd=None, input=None, **kw):
        self.calls.append({"cmd": cmd, "idle": idle_timeout, "env": env, "cwd": cwd, "input": input})
        if self.gate is not None:
            await self.gate.wait()
        if self.raises:
            raise self.raises
        for line in self.lines:
            r = on_line(line)
            if asyncio.iscoroutine(r):
                await r
        return ProcResult(self.rc, "", self.stderr)


@pytest.fixture
def env(tmp_path):
    st = Store(tmp_path / "d.db")
    root = tmp_path / "proj"
    root.mkdir()
    st.set_setting("delegate.roots", [str(root)])
    return st, root, FakeBus(), Ledger(st)


def make(env, run=None, **kw):
    st, root, bus, ledger = env
    return Delegate(Config(), st, ledger=ledger, run=run or FakeRun(), bus=bus, **kw)


# ---- PX-04 store -------------------------------------------------------------------------------------------------

async def test_submit_returns_job_id_immediately_and_persists_result(env):
    st, root, bus, ledger = env
    d = make(env)
    job = await d.submit("summarize the repo", str(root))
    assert job["id"] and job["status"] in ("queued", "running")
    done = await d.wait(job["id"])
    assert done["status"] == "done"
    assert done["result"] == "all done"
    assert done["session_id"] == "sess-1"
    assert done["cost_usd"] == pytest.approx(0.0123)
    assert done["tokens"] == 150
    assert (await d.status(job["id"]))["status"] == "done"
    assert [j["id"] for j in d.list()] == [job["id"]]


async def test_unknown_job_is_not_found(env):
    d = make(env)
    with pytest.raises(NotFound):
        await d.status("nope")


# ---- PX-05 roots -------------------------------------------------------------------------------------------------

async def test_no_roots_configured_denies_everything(env, tmp_path):
    st, root, *_ = env
    st.set_setting("delegate.roots", [])
    with pytest.raises(PolicyDenied):
        await make(env).submit("x", str(root))


async def test_cwd_outside_roots_is_denied(env, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    with pytest.raises(PolicyDenied):
        await make(env).submit("x", str(other))


async def test_dotdot_escape_is_denied(env):
    st, root, *_ = env
    with pytest.raises(PolicyDenied):
        await make(env).submit("x", str(root / ".." / ".."))


async def test_sibling_directory_sharing_a_name_prefix_is_denied(env, tmp_path):
    sibling = tmp_path / "proj-evil"
    sibling.mkdir()
    with pytest.raises(PolicyDenied):
        await make(env).submit("x", str(sibling))


async def test_subdirectory_of_root_is_allowed(env):
    st, root, *_ = env
    sub = root / "a" / "b"
    sub.mkdir(parents=True)
    d = make(env)
    job = await d.submit("x", str(sub))
    assert (await d.wait(job["id"]))["status"] == "done"


async def test_symlink_out_of_root_is_denied(env, tmp_path):
    st, root, *_ = env
    outside = tmp_path / "outside"
    outside.mkdir()
    link = root / "link"
    try:
        os.symlink(outside, link, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("cannot create symlinks here")
    with pytest.raises(PolicyDenied):
        await make(env).submit("x", str(link))


@pytest.mark.skipif(sys.platform != "win32", reason="Windows drive-letter case")
async def test_windows_drive_letter_case_does_not_matter(env):
    st, root, *_ = env
    swapped = str(root)[0].swapcase() + str(root)[1:]
    d = make(env)
    job = await d.submit("x", swapped)
    assert (await d.wait(job["id"]))["status"] == "done"


async def test_missing_directory_is_rejected(env):
    st, root, *_ = env
    with pytest.raises((NotFound, Validation)):
        await make(env).submit("x", str(root / "nope"))


# ---- PX-06 command -----------------------------------------------------------------------------------------------

def test_build_cmd_never_skips_permissions_in_any_mode():
    for mode in ("plan", "edit", "shell"):
        cmd = build_cmd(Config(), "p", mode, budget_usd=1.0)
        assert "--dangerously-skip-permissions" not in cmd
        assert "--output-format" in cmd and cmd[cmd.index("--output-format") + 1] == "stream-json"


def test_plan_mode_is_read_only():
    cmd = build_cmd(Config(), "p", "plan", budget_usd=1.0)
    allowed = cmd[cmd.index("--allowedTools") + 1:]
    joined = " ".join(allowed)
    assert "Read" in joined and "Grep" in joined and "Glob" in joined
    assert "Edit" not in joined.split("--disallowedTools")[0] and "Bash" not in joined.split("--disallowedTools")[0]
    assert "--disallowedTools" in cmd
    assert "acceptEdits" not in cmd


def test_edit_mode_accepts_edits_and_uses_stack_allowlist():
    cmd = build_cmd(Config(), "p", "edit", budget_usd=1.0, stack="web")
    assert cmd[cmd.index("--permission-mode") + 1] == "acceptEdits"
    assert "Bash(npm:*)" in cmd and "Edit" in cmd


def test_budget_and_resume_flags():
    cmd = build_cmd(Config(), "p", "plan", budget_usd=0.75, session_id="abc")
    assert cmd[cmd.index("--max-budget-usd") + 1] == "0.75"
    assert cmd[cmd.index("--resume") + 1] == "abc"
    assert "--max-budget-usd" in cmd and "--resume" not in build_cmd(Config(), "p", "plan", budget_usd=1)


def test_unknown_mode_is_rejected():
    with pytest.raises(Validation):
        build_cmd(Config(), "p", "root", budget_usd=1)


def test_parse_line_extracts_session_cost_usage_and_ignores_garbage():
    state = {"accum": "", "tool_notes": []}
    assert parse_line("not json", state) is None
    assert parse_line(ev(type="system", session_id="s9"), state) is None
    assert state["session_id"] == "s9"
    assert parse_line(ev(type="result", subtype="success", is_error=False, result="R", total_cost_usd=0.5,
                         usage={"input_tokens": 3, "output_tokens": 4}), state) == "R"
    assert state["cost_usd"] == 0.5 and state["tokens"] == 7 and state["is_error"] is False


# ---- PX-07 runner ------------------------------------------------------------------------------------------------

async def test_runs_in_cwd_and_streams_output_events(env):
    st, root, bus, ledger = env
    run = FakeRun()
    d = make(env, run=run)
    job = await d.submit("go", str(root))
    await d.wait(job["id"])
    assert os.path.normcase(run.calls[0]["cwd"]) == os.path.normcase(str(root.resolve()))
    kinds = [t for t, _ in bus.events]
    assert "delegate_output" in kinds and "delegate_status" in kinds
    out = [data for t, data in bus.events if t == "delegate_output"]
    assert out[0]["job_id"] == job["id"] and "work" in out[0]["text"]


async def test_nonzero_exit_is_failed_with_error_text(env):
    st, root, *_ = env
    d = make(env, run=FakeRun(lines=[], rc=2, stderr="boom: not logged in"))
    job = await d.submit("go", str(root))
    done = await d.wait(job["id"])
    assert done["status"] == "failed" and "boom" in done["error"]


async def test_cli_error_result_is_failed(env):
    st, root, *_ = env
    lines = [ev(type="result", subtype="error_during_execution", is_error=True, result="it broke", total_cost_usd=0.01,
                usage={"input_tokens": 1, "output_tokens": 1})]
    d = make(env, run=FakeRun(lines=lines, rc=1))
    done = await d.wait((await d.submit("go", str(root)))["id"])
    assert done["status"] == "failed" and "it broke" in done["error"]


async def test_idle_timeout_marks_failed(env):
    from kai.errors import Timeout
    st, root, *_ = env
    d = make(env, run=FakeRun(raises=Timeout("claude idle for 1s with no output")), idle_timeout=1)
    done = await d.wait((await d.submit("go", str(root)))["id"])
    assert done["status"] == "failed" and "idle" in done["error"]


async def test_cancel_stops_a_running_job_and_keeps_partial_state(env):
    st, root, *_ = env
    gate = asyncio.Event()
    d = make(env, run=FakeRun(gate=gate))
    job = await d.submit("go", str(root))
    await asyncio.sleep(0)  # let the runner start
    cancelled = await d.cancel(job["id"])
    assert cancelled["status"] == "cancelled"
    assert (await d.wait(job["id"]))["status"] == "cancelled"


async def test_cancel_finished_job_is_a_conflict(env):
    st, root, *_ = env
    d = make(env)
    job = await d.submit("go", str(root))
    await d.wait(job["id"])
    with pytest.raises(Conflict):
        await d.cancel(job["id"])


async def test_concurrency_cap_queues_extra_jobs(env):
    st, root, *_ = env
    gate = asyncio.Event()
    run = FakeRun(gate=gate)
    d = make(env, run=run, max_concurrent=1)
    a = await d.submit("a", str(root))
    b = await d.submit("b", str(root))
    await asyncio.sleep(0.05)
    assert (await d.status(a["id"]))["status"] == "running"
    assert (await d.status(b["id"]))["status"] == "queued"
    gate.set()
    assert (await d.wait(a["id"]))["status"] == "done"
    assert (await d.wait(b["id"]))["status"] == "done"


# ---- PX-08 budget + ledger ---------------------------------------------------------------------------------------

async def test_cost_and_tokens_land_in_the_ledger_as_delegate(env):
    st, root, bus, ledger = env
    d = make(env)
    job = await d.submit("go", str(root))
    await d.wait(job["id"])
    row = st.conn.execute("select * from usage where feature='delegate'").fetchone()
    assert row["provider"] == "claude" and row["external"] == 1
    assert row["cost_usd"] == pytest.approx(0.0123) and row["in_tokens"] + row["out_tokens"] == 150
    assert row["ref"] == job["id"] and row["estimated"] == 0


async def test_missing_usage_is_recorded_as_estimate(env):
    st, root, *_ = env
    lines = [ev(type="result", subtype="success", is_error=False, result="x" * 400, session_id="s")]
    d = make(env, run=FakeRun(lines=lines))
    await d.wait((await d.submit("p" * 80, str(root)))["id"])
    row = st.conn.execute("select * from usage where feature='delegate'").fetchone()
    assert row["estimated"] == 1 and row["in_tokens"] > 0 and row["out_tokens"] > 0


async def test_per_job_cap_is_passed_to_cli_and_clamped_to_hard_cap(env):
    st, root, *_ = env
    st.set_setting("delegate.max_budget_usd", 2.0)
    run = FakeRun()
    d = make(env, run=run)
    await d.wait((await d.submit("a", str(root), budget_usd=0.5))["id"])
    await d.wait((await d.submit("b", str(root), budget_usd=99))["id"])
    caps = [c["cmd"][c["cmd"].index("--max-budget-usd") + 1] for c in run.calls]
    assert caps == ["0.5", "2.0"]


async def test_monthly_cap_blocks_new_jobs(env):
    st, root, bus, ledger = env
    st.set_setting("delegate.monthly_usd", 1.0)
    ledger.record("claude", "m", "delegate", 1, 1, external=True, cost_usd=1.5, feature="delegate", ref="old")
    with pytest.raises(BudgetStop):
        await make(env).submit("go", str(root))


async def test_cli_budget_error_result_is_budget_exceeded_and_keeps_partial(env):
    st, root, *_ = env
    lines = [ev(type="stream_event", event={"delta": {"text": "partial work"}}),
             ev(type="result", subtype="error_max_budget_usd", is_error=True, result="", total_cost_usd=0.51,
                usage={"input_tokens": 5, "output_tokens": 5})]
    d = make(env, run=FakeRun(lines=lines, rc=1))
    done = await d.wait((await d.submit("go", str(root)))["id"])
    assert done["status"] == "budget_exceeded"
    assert "partial work" in done["transcript"]


async def test_external_token_budget_gate_is_consulted(env):
    st, root, *_ = env

    class Stop:
        def check(self):
            raise BudgetStop("External daily token cap reached.")

    with pytest.raises(BudgetStop):
        await make(env, budgets=Stop()).submit("go", str(root))


# ---- PX-09 resume + interrupted ----------------------------------------------------------------------------------

async def test_continue_resumes_the_same_session_and_cwd(env):
    st, root, *_ = env
    run = FakeRun()
    d = make(env, run=run)
    first = await d.submit("start", str(root))
    await d.wait(first["id"])
    again = await d.continue_(first["id"], "keep going")
    done = await d.wait(again["id"])
    assert done["status"] == "done"
    cmd = run.calls[1]["cmd"]
    assert cmd[cmd.index("--resume") + 1] == "sess-1"
    assert os.path.normcase(run.calls[1]["cwd"]) == os.path.normcase(run.calls[0]["cwd"])


async def test_continue_a_running_job_is_a_conflict(env):
    st, root, *_ = env
    gate = asyncio.Event()
    d = make(env, run=FakeRun(gate=gate))
    job = await d.submit("go", str(root))
    await asyncio.sleep(0)
    with pytest.raises(Conflict):
        await d.continue_(job["id"], "more")
    gate.set()
    await d.wait(job["id"])


async def test_continue_without_session_is_rejected(env):
    st, root, *_ = env
    lines = [ev(type="result", subtype="success", is_error=False, result="x", total_cost_usd=0,
                usage={"input_tokens": 1, "output_tokens": 1})]
    d = make(env, run=FakeRun(lines=lines))
    job = await d.submit("go", str(root))
    await d.wait(job["id"])
    with pytest.raises(Validation):
        await d.continue_(job["id"], "more")


async def test_running_jobs_become_interrupted_on_restart_and_are_not_rerun(env):
    st, root, *_ = env
    gate = asyncio.Event()
    d1 = make(env, run=FakeRun(gate=gate))
    job = await d1.submit("go", str(root))
    for _ in range(100):  # wait until the runner really marked it running
        if (await d1.status(job["id"]))["status"] == "running":
            break
        await asyncio.sleep(0.01)
    run2 = FakeRun()
    d2 = make(env, run=run2)  # new process: constructor reconciles
    assert (await d2.status(job["id"]))["status"] == "interrupted"
    await asyncio.sleep(0.05)
    assert run2.calls == []
    gate.set()
    await asyncio.sleep(0.05)

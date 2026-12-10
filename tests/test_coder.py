"""Coder v2 (PC-25/C-H2 async stream-json + idle timeout, PC-26/C-H3 session continuity).

`Fake` used to return one `subprocess.CompletedProcess` per (sync) call; the new transport is async and line-
streamed, so the fake now feeds pre-scripted lines to the same `on_line` callback the real `aio.stream_process_lines`
would drive, and returns an `aio.ProcResult`. Every behavioural guarantee the old sync tests expressed (budget
checked before spawning, risky-prompt approval gate, per-task branch, model/effort on the command line, token/cost
recording, trace row, non-zero exit raises, approved risky action runs) is re-expressed here against that new shape.
"""
import inspect
import json

import pytest

from kai import aio
from kai.coder import Coder, NeedsApproval, check_risky
from kai.config import Config
from kai.errors import Timeout
from kai.store import BudgetExceeded, Store


def result_line(result="patched", session_id="sess-1", input_tokens=10, output_tokens=5):
    return json.dumps({"type": "result", "subtype": "success", "session_id": session_id,
                       "result": result, "usage": {"input_tokens": input_tokens, "output_tokens": output_tokens}}) + "\n"


def delta_line(text):
    return json.dumps({"type": "stream_event", "event": {"type": "content_block_delta",
                                                          "delta": {"type": "text_delta", "text": text}}}) + "\n"


def init_line(session_id="sess-1"):
    return json.dumps({"type": "system", "subtype": "init", "session_id": session_id}) + "\n"


class FakeStream:
    """Stand-in for `aio.stream_process_lines`: records every call and feeds `lines` to `on_line` as if they had
    arrived over the wire, then returns a `ProcResult`."""

    def __init__(self, lines=(), rc=0, stderr=""):
        self.calls = []
        self.lines, self.rc, self.stderr = list(lines), rc, stderr

    async def __call__(self, cmd, *, idle_timeout, on_line, env=None, cwd=None, input=None, **kw):
        self.calls.append((cmd, cwd, idle_timeout))
        self.input = input
        for line in self.lines:
            r = on_line(line)
            if inspect.isawaitable(r):
                await r
        return aio.ProcResult(self.rc, "".join(self.lines), self.stderr)


class StallingStream:
    """Simulates `aio.stream_process_lines`'s own idle-timeout breach: no output ever arrives, so the real
    helper would raise `Timeout` after killing the child - this fake raises it directly rather than actually
    sleeping past `idle_timeout` in the test."""

    def __init__(self):
        self.calls = []
        self.killed = False

    async def __call__(self, cmd, *, idle_timeout, on_line, env=None, cwd=None, input=None, **kw):
        self.calls.append((cmd, cwd, idle_timeout))
        self.killed = True
        raise Timeout(f"idle for {idle_timeout}s with no output")


class BusSpy:
    def __init__(self):
        self.events = []

    def publish(self, type_, data):
        self.events.append((type_, data))


@pytest.fixture
def env(tmp_path):
    return Store(tmp_path / "k.db"), tmp_path


def test_risky_detection():
    for bad in ["git push --force origin main", "rm -rf /", "delete all files", "git push -f",
                "deploy to production", "DROP TABLE users"]:
        assert check_risky(bad), bad
    assert not check_risky("add dark mode toggle")


async def test_run_claude_records_trace_and_tokens(env):
    st, tmp = env
    tid = st.create_task("cli", "me", "x")
    f = FakeStream([init_line(), delta_line("pat"), delta_line("ched"), result_line("patched")])
    c = Coder(Config(), st, run=f, git=lambda *a, **k: None)
    res = await c.run(tid, "add feature", repo=tmp, backend="claude")
    assert res == "patched"
    assert st.get_task(tid)["cloud_tokens"] == 15
    assert st.get_trace(tid)[-1]["agent"] == "coder"
    assert "claude" in f.calls[0][0][0].lower()
    assert f.calls[0][1] == tmp


async def test_gemini_backend_plain_text_estimates_tokens(env):
    st, tmp = env
    tid = st.create_task("cli", "me", "x")
    f = FakeStream(["x" * 400])
    c = Coder(Config(), st, run=f, git=lambda *a, **k: None)
    await c.run(tid, "p" * 40, repo=tmp, backend="gemini")
    assert st.get_task(tid)["cloud_tokens"] == 110  # (400+40)/4


async def test_branch_created_per_task(env):
    st, tmp = env
    tid = st.create_task("cli", "me", "x")
    seen = []
    c = Coder(Config(), st, run=FakeStream([result_line()]), git=lambda repo, *args: seen.append(args))
    await c.run(tid, "p", repo=tmp)
    assert ("switch", "-C", f"task/{tid}") in seen


async def test_risky_prompt_requires_approval(env):
    st, tmp = env
    tid = st.create_task("cli", "me", "x")
    f = FakeStream([])
    c = Coder(Config(), st, run=f, git=lambda *a, **k: None)
    with pytest.raises(NeedsApproval):
        await c.run(tid, "git push --force", repo=tmp)
    assert f.calls == []
    row = st.conn.execute("select kind,status from approval").fetchone()
    assert row["kind"] == "action" and row["status"] == "pending"


async def test_budget_blocks_call(env):
    st, tmp = env
    tid = st.create_task("cli", "me", "x")
    st.add_tokens(tid, 999)
    f = FakeStream([])
    c = Coder(Config(), st, run=f, git=lambda *a, **k: None, per_task_budget=500)
    with pytest.raises(BudgetExceeded):
        await c.run(tid, "p", repo=tmp)
    assert f.calls == []


async def test_failure_raises(env):
    st, tmp = env
    tid = st.create_task("cli", "me", "x")
    c = Coder(Config(), st, run=FakeStream(["boom"], rc=1), git=lambda *a, **k: None)
    with pytest.raises(RuntimeError, match="boom"):
        await c.run(tid, "p", repo=tmp)


async def test_approved_action_runs(env):
    st, tmp = env
    tid = st.create_task("cli", "me", "x")
    c = Coder(Config(), st, run=FakeStream([result_line()]), git=lambda *a, **k: None)
    await c.run(tid, "rm -rf build", repo=tmp, approved=True)


async def test_default_backend_claude_sonnet5_low(env):
    st, tmp = env
    tid = st.create_task("cli", "me", "x")
    f = FakeStream([result_line()])
    await Coder(Config(), st, run=f, git=lambda *a, **k: None).run(tid, "p", repo=tmp)
    cmd = f.calls[0][0]
    assert cmd[cmd.index("--model") + 1] == "claude-sonnet-5"
    assert cmd[cmd.index("--effort") + 1] == "low"


async def test_claude_may_run_pytest(env):
    st, tmp = env
    tid = st.create_task("cli", "me", "x")
    f = FakeStream([result_line()])
    await Coder(Config(), st, run=f, git=lambda *a, **k: None).run(tid, "p", repo=tmp)
    assert "--allowedTools" in f.calls[0][0]
    assert any("pytest" in a for a in f.calls[0][0])


async def test_never_passes_dangerously_skip_permissions(env):
    st, tmp = env
    tid = st.create_task("cli", "me", "x")
    f = FakeStream([result_line()])
    await Coder(Config(), st, run=f, git=lambda *a, **k: None).run(tid, "p", repo=tmp)
    assert "--dangerously-skip-permissions" not in f.calls[0][0]


# ---- PC-25: idle timeout + streaming bus events

async def test_idle_timeout_raises_and_process_considered_killed(env):
    st, tmp = env
    tid = st.create_task("cli", "me", "x")
    f = StallingStream()
    c = Coder(Config(), st, run=f, git=lambda *a, **k: None, idle_timeout=1)
    with pytest.raises(Timeout):
        await c.run(tid, "p", repo=tmp)
    assert f.killed
    assert f.calls[0][2] == 1  # idle_timeout threaded through to the transport


async def test_coder_output_bus_events_carry_task_id_and_text(env):
    st, tmp = env
    tid = st.create_task("cli", "me", "x")
    bus = BusSpy()
    f = FakeStream([init_line(), delta_line("hello "), delta_line("world"), result_line("hello world")])
    c = Coder(Config(), st, run=f, git=lambda *a, **k: None, bus=bus)
    await c.run(tid, "p", repo=tmp, backend="claude")
    kinds = [t for t, _ in bus.events]
    assert kinds and all(k == "coder_output" for k in kinds)
    texts = [d["text"] for _, d in bus.events]
    assert texts == ["hello ", "world", "hello world"]
    for _, d in bus.events:
        assert d["task_id"] == tid and d["type"] == "coder_output"


async def test_no_bus_no_events_published(env):
    st, tmp = env
    tid = st.create_task("cli", "me", "x")
    f = FakeStream([delta_line("x"), result_line("x")])
    c = Coder(Config(), st, run=f, git=lambda *a, **k: None)  # bus=None (default)
    await c.run(tid, "p", repo=tmp)  # must not raise for lack of a bus


async def test_unparsable_stream_json_line_is_skipped_not_fatal(env):
    st, tmp = env
    tid = st.create_task("cli", "me", "x")
    f = FakeStream(["not json at all\n", result_line("ok anyway")])
    c = Coder(Config(), st, run=f, git=lambda *a, **k: None)
    res = await c.run(tid, "p", repo=tmp)
    assert res == "ok anyway"


# ---- PC-26: session continuity

async def test_session_id_captured_and_persisted(env):
    st, tmp = env
    tid = st.create_task("cli", "me", "x")
    f = FakeStream([init_line("sess-42"), result_line("done", session_id="sess-42")])
    c = Coder(Config(), st, run=f, git=lambda *a, **k: None)
    await c.run(tid, "p", repo=tmp)
    assert st.get_task(tid)["coder_session"] == "sess-42"


async def test_second_call_resumes_captured_session(env):
    st, tmp = env
    tid = st.create_task("cli", "me", "x")
    f1 = FakeStream([init_line("sess-7"), result_line("first", session_id="sess-7")])
    c = Coder(Config(), st, run=f1, git=lambda *a, **k: None)
    await c.run(tid, "step one", repo=tmp)
    assert "--resume" not in f1.calls[0][0]  # first step: no prior session to resume

    f2 = FakeStream([result_line("second", session_id="sess-7")])
    c2 = Coder(Config(), st, run=f2, git=lambda *a, **k: None)
    await c2.run(tid, "step two", repo=tmp)
    cmd2 = f2.calls[0][0]
    assert cmd2[cmd2.index("--resume") + 1] == "sess-7"


async def test_gemini_backend_never_gets_resume_flag(env):
    st, tmp = env
    tid = st.create_task("cli", "me", "x")
    f = FakeStream(["ok"])
    c = Coder(Config(), st, run=f, git=lambda *a, **k: None)  # constructing it adds task.coder_session
    with st.conn:
        st.conn.execute("update task set coder_session=? where id=?", ("sess-should-not-apply", tid))
    await c.run(tid, "p", repo=tmp, backend="gemini")
    assert "--resume" not in f.calls[0][0]

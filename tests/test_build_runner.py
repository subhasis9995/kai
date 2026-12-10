"""PBD-03b / BD-2, BD-L4: the real `claude -p` runner for build phases (fake process, nothing is spent)."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from kai.build.runner import ClaudeRunner, read_rule
from kai.config import Config
from kai.errors import BudgetStop
from kai.store import Store


def result_line(**kw):
    ev = {"type": "result", "subtype": "success", "is_error": False, "result": "done it", "session_id": "sess-1", "total_cost_usd": 0.42,
          "usage": {"input_tokens": 10, "output_tokens": 5, "cache_creation_input_tokens": 100, "cache_read_input_tokens": 200}}
    ev.update(kw)
    return json.dumps(ev) + "\n"


class FakeProc:
    def __init__(self, lines, rc=0, err=""):
        self.lines, self.rc, self.err, self.calls = lines, rc, err, []

    async def __call__(self, cmd, *, idle_timeout, on_line, cwd=None, input=None, env=None):
        self.calls.append({"cmd": cmd, "cwd": cwd, "input": input, "idle": idle_timeout})
        for ln in self.lines:
            on_line(ln)
        return SimpleNamespace(returncode=self.rc, stdout="", stderr=self.err)


class Ledger:
    def __init__(self):
        self.rows = []

    def record(self, *a, **kw):
        self.rows.append((a, kw))


class Bus:
    def __init__(self):
        self.events = []

    def publish(self, t, d):
        self.events.append((t, d))


@pytest.fixture
def ws(tmp_path):
    d = tmp_path / "proj"
    d.mkdir()
    return d


def make(tmp_path, ws, proc, **kw):
    st = Store(tmp_path / "r.db")
    st.set_setting("delegate.roots", [str(tmp_path)])
    skills = tmp_path / "skills"
    skills.mkdir(exist_ok=True)
    return ClaudeRunner(Config(home=tmp_path), st, run=proc, skill_dirs=[skills], **kw), st


def test_read_rule_turns_a_path_into_a_claude_allow_rule():
    assert read_rule("C:\\Users\\dev\\.agents\\skills") == "Read(//c/Users/dev/.agents/skills/**)"
    assert read_rule("/home/me/skills") == "Read(//home/me/skills/**)"


async def test_command_is_unattended_safe_and_prompt_goes_through_stdin(tmp_path, ws):
    proc = FakeProc([result_line()])
    r, _ = make(tmp_path, ws, proc)
    res = await r("Do the thing", phase="prd", cwd=str(ws), budget_usd=1.5, job_id="bld_1")
    call = proc.calls[0]
    cmd = call["cmd"]
    assert call["input"].endswith("Do the thing") or "Do the thing" in call["input"]
    assert "Do the thing" not in " ".join(cmd) and cmd[1] == "-p"
    assert "--dangerously-skip-permissions" not in cmd
    assert cmd[cmd.index("--permission-mode") + 1] == "acceptEdits"
    assert cmd[cmd.index("--max-budget-usd") + 1] == "1.5"
    assert "--output-format" in cmd and "stream-json" in cmd
    allowed = cmd[cmd.index("--allowedTools") + 1:]
    assert "Bash(uv:*)" in allowed and "Bash(git:*)" in allowed and "Bash(python:*)" in allowed and any(a.startswith("Read(//") for a in allowed)
    assert "WebFetch" not in allowed and "Bash" not in allowed                   # no bare shell, no web in build runs
    assert "--add-dir" in cmd and call["cwd"] == str(ws.resolve())
    assert res.ok and res.cost == pytest.approx(0.42) and res.text == "done it" and res.session_id == "sess-1"


async def test_resume_flag_only_when_a_session_is_given(tmp_path, ws):
    proc = FakeProc([result_line()])
    r, _ = make(tmp_path, ws, proc)
    await r("x", phase="prd", cwd=str(ws), session_id="abc")
    assert proc.calls[0]["cmd"][proc.calls[0]["cmd"].index("--resume") + 1] == "abc"
    await r("x", phase="prd", cwd=str(ws))
    assert "--resume" not in proc.calls[1]["cmd"]


async def test_stack_tools_follow_the_workspace(tmp_path, ws):
    (ws / "package.json").write_text("{}", encoding="utf8")
    proc = FakeProc([result_line()])
    r, _ = make(tmp_path, ws, proc)
    await r("x", phase="build", cwd=str(ws))
    assert "Bash(npm:*)" in proc.calls[0]["cmd"]


async def test_ledger_bus_and_tail(tmp_path, ws):
    text_line = json.dumps({"type": "stream_event", "event": {"delta": {"text": "writing prd"}}}) + "\n"
    proc = FakeProc([text_line, result_line()])
    led, bus = Ledger(), Bus()
    r, _ = make(tmp_path, ws, proc, ledger=led, bus=bus)
    await r("x", phase="prd", cwd=str(ws), job_id="bld_9")
    (a, kw), = led.rows
    assert a[0] == "claude" and kw["feature"] == "build" and kw["ref"] == "bld_9" and kw["cost_usd"] == pytest.approx(0.42) and kw["ok"] is True
    assert ("build_output", {"job_id": "bld_9", "text": "writing prd"}) in bus.events
    assert "writing prd" in r.tail("bld_9")
    assert r.tail("nope") == ""


async def test_an_error_result_is_a_failed_run_with_the_cost_kept(tmp_path, ws):
    proc = FakeProc([result_line(is_error=True, result="Prompt is too long", total_cost_usd=0.1)])
    r, _ = make(tmp_path, ws, proc)
    res = await r("x", phase="prd", cwd=str(ws))
    assert not res.ok and "too long" in res.error and res.cost == pytest.approx(0.1)


async def test_the_run_budget_cap_is_reported_as_such(tmp_path, ws):
    proc = FakeProc([result_line(subtype="error_max_budget_usd", is_error=True, result="", total_cost_usd=1.5)])
    r, _ = make(tmp_path, ws, proc)
    res = await r("x", phase="prd", cwd=str(ws), budget_usd=1.5)
    assert not res.ok and "budget" in res.error.lower() and res.cost == pytest.approx(1.5)


async def test_nonzero_exit_without_a_result_uses_stderr(tmp_path, ws):
    proc = FakeProc([], rc=2, err="claude: command crashed")
    r, _ = make(tmp_path, ws, proc)
    res = await r("x", phase="prd", cwd=str(ws))
    assert not res.ok and "crashed" in res.error


async def test_a_folder_outside_the_delegate_roots_is_refused_without_running(tmp_path, ws):
    proc = FakeProc([result_line()])
    r, st = make(tmp_path, ws, proc)
    st.set_setting("delegate.roots", [str(tmp_path / "elsewhere")])
    res = await r("x", phase="prd", cwd=str(ws))
    assert not res.ok and "allowed" in res.error and proc.calls == []


async def test_global_budget_stop_becomes_a_failed_result(tmp_path, ws):
    class Budgets:
        def check(self):
            raise BudgetStop("Daily budget reached.")
    proc = FakeProc([result_line()])
    r, _ = make(tmp_path, ws, proc, budgets=Budgets())
    res = await r("x", phase="prd", cwd=str(ws))
    assert not res.ok and "Daily budget" in res.error and proc.calls == []


def test_missing_tools_are_named(tmp_path, ws, monkeypatch):
    r, _ = make(tmp_path, ws, FakeProc([]))
    monkeypatch.setattr("kai.build.runner.shutil.which", lambda n: None if n in ("uv", "npx") else f"/bin/{n}")
    assert r.missing() == ["uv", "npx"] and r.probe() is False
    monkeypatch.setattr("kai.build.runner.shutil.which", lambda n: f"/bin/{n}")
    assert r.missing() == []

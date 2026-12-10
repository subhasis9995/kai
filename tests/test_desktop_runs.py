"""Desktop work as `kind="desktop"` durable runs (PC-35, spec C-D5): trace + handoff, mirroring the
pattern PC-19..PC-23 already established for browser/routine/chat runs. Uses a REAL `Cognition` +
`Executor` + `ToolRegistry` (same recipe as `tests/test_chat_runs.py`'s own `make_env`) driven by a
deterministic `ScriptedModel`, and a REAL `DesktopManager` with an injected `FakeUiaBackend` - never a
real window. `run_async=False` makes `start`/`resume` run to completion synchronously, so tests need no
polling/joining."""
import pytest
from tests._desktop_fakes import FakeUiaBackend, notepad_fixture

from kai.agent_loop import Act, Final, ScriptedModel
from kai.audit import Audit
from kai.cognition import Cognition
from kai.desktop.runs import DesktopRuns, scoped_registry
from kai.desktop.uia import DesktopManager, register_desktop_tools
from kai.errors import Conflict
from kai.executor import Executor
from kai.grants import Grants
from kai.killswitch import KillSwitch
from kai.receipts import Receipts
from kai.reviews import Reviews
from kai.store import Store
from kai.tools_registry import Risk, Tool, ToolRegistry


def _delete_fixture():
    fx = notepad_fixture()
    fx[0]["elements"] = fx[0]["elements"] + [
        {"ref": "e_delete", "role": "ButtonControl", "name": "Delete all", "automation_id": "",
         "rect": [0, 0, 10, 10], "enabled": True, "value": ""},
    ]
    return fx


def make_env(tmp_path, name="desktopruns.db", foreground_ok=True, fixture=None):
    st = Store(tmp_path / name)
    audit = Audit(st)
    dm = DesktopManager(backend=FakeUiaBackend(fixture or notepad_fixture(), foreground_ok=foreground_ok))
    dm.grant_app("notepad.exe")
    full_reg = ToolRegistry()
    register_desktop_tools(full_reg, dm)
    reg = scoped_registry(full_reg)
    ex = Executor(reg, Reviews(st, audit), Receipts(st), audit, Grants(st), KillSwitch(st))
    return st, dm, full_reg, reg, ex, audit


def make_runs(st, reg, ex, script, ctx_factory=None):
    """`model_factory` must return the SAME `ScriptedModel` instance every call (mirrors
    `test_chat_runs.py`'s own `make_env`/`model_factory=lambda: model`) - `Cognition` calls its model
    factory fresh on every `stream()`/`run()` invocation (start, then again on each resume), and a
    `ScriptedModel` tracks how far through its script it has gotten as internal state; a factory that
    built a brand-new one each call would silently replay the script from the top on every resume."""
    model = ScriptedModel(script)
    cog = Cognition(reg, ex, llm=None, model_factory=lambda: model)
    return DesktopRuns(st, cog, ctx_factory=ctx_factory, run_async=False)


def test_scoped_registry_only_includes_desktop_tools_and_request_user():
    full = ToolRegistry()
    dm = DesktopManager(backend=FakeUiaBackend(notepad_fixture()))
    register_desktop_tools(full, dm)
    from pydantic import BaseModel

    class Args(BaseModel):
        pass
    full.register(Tool("mail_send", "unrelated", Args, Risk.WRITE_EXTERNAL, lambda: "sent"))
    full.register(Tool("request_user", "ask the user", Args, Risk.READ, lambda: "asked"))
    scoped = scoped_registry(full)
    names = {t.name for t in scoped.list()}
    assert "mail_send" not in names
    assert "request_user" in names
    assert all(n.startswith("desktop_") or n == "request_user" for n in names)


def test_start_completes_a_simple_perceive_and_finishes_done(tmp_path):
    st, dm, full_reg, reg, ex, audit = make_env(tmp_path)
    script = [Act("desktop_perceive", {"target": "notepad.exe"}), Final("perceived the window")]
    runs = make_runs(st, reg, ex, script)

    row = runs.start("perceive notepad")
    assert row["kind"] == "desktop"
    assert row["status"] == "done"
    assert row["final"] == "perceived the window"
    assert any("desktop_perceive" in h for h in row["history"] if h.startswith("ACTION"))
    assert any(t["type"] == "tool_call" and t["tool"] == "desktop_perceive" for t in row["trace"])
    assert any(t["type"] == "tool_result" for t in row["trace"])


def test_destructive_click_pauses_awaiting_review_and_resumes_after_approval(tmp_path):
    st, dm, full_reg, reg, ex, audit = make_env(tmp_path, fixture=_delete_fixture())
    script = [Act("desktop_focus", {"target": "notepad.exe"}),
             Act("desktop_click", {"x": 1, "y": 1, "ref": "e_delete"}),
             Final("deleted")]
    runs = make_runs(st, reg, ex, script)

    row = runs.start("delete everything")
    assert row["status"] == "awaiting_review"
    assert row["review_id"]
    assert any(t.get("status") == "review" for t in row["trace"])

    # approving the review the same way `/api/reviews/{id}/decide` does (Executor.resolve actually runs
    # the tool and marks the review "executed"), then resuming lets the scripted model reach Final
    approved = ex.resolve(row["review_id"], True)
    assert approved.status == "ok"
    resumed = runs.resume(row["id"])
    assert resumed["status"] == "done"
    assert resumed["final"] == "deleted"


def test_resume_refuses_while_review_still_pending(tmp_path):
    st, dm, full_reg, reg, ex, audit = make_env(tmp_path, fixture=_delete_fixture())
    script = [Act("desktop_focus", {"target": "notepad.exe"}),
             Act("desktop_click", {"x": 1, "y": 1, "ref": "e_delete"}), Final("deleted")]
    runs = make_runs(st, reg, ex, script)
    row = runs.start("delete everything")
    assert row["status"] == "awaiting_review"
    with pytest.raises(Conflict):
        runs.resume(row["id"])


def test_focus_failure_pauses_needs_user(tmp_path):
    """SetForegroundWindow refused (FakeUiaBackend(foreground_ok=False)) -> NeedsUser -> the run pauses
    at `needs_user` rather than lying about having focused the window (C-D2)."""
    st, dm, full_reg, reg, ex, audit = make_env(tmp_path, foreground_ok=False)
    script = [Act("desktop_focus", {"target": "notepad.exe"}), Final("done")]
    runs = make_runs(st, reg, ex, script)

    row = runs.start("focus notepad")
    assert row["status"] == "needs_user"
    assert row["reason"]


def test_resume_after_needs_user_continues_the_script(tmp_path):
    st, dm, full_reg, reg, ex, audit = make_env(tmp_path, foreground_ok=False)
    script = [Act("desktop_focus", {"target": "notepad.exe"}), Final("done")]
    runs = make_runs(st, reg, ex, script)
    row = runs.start("focus notepad")
    assert row["status"] == "needs_user"

    # the user fixed it in real life (out of band); the operator says Done and the SAME scripted
    # model (which has no more Act steps queued) reaches its Final on resume
    resumed = runs.resume(row["id"], note="I clicked the window myself")
    assert resumed["status"] == "done"
    assert resumed["final"] == "done"


def test_cancel_an_already_finished_run_is_a_conflict(tmp_path):
    st, dm, full_reg, reg, ex, audit = make_env(tmp_path)
    script = [Final("done immediately")]
    runs = make_runs(st, reg, ex, script)
    row = runs.start("say done")
    assert row["status"] == "done"
    with pytest.raises(Conflict):
        runs.cancel(row["id"])


def test_list_only_returns_desktop_kind_runs(tmp_path):
    st, dm, full_reg, reg, ex, audit = make_env(tmp_path)
    runs = make_runs(st, reg, ex, [Final("one")])
    row = runs.start("first")
    rows = runs.list()
    assert [r["id"] for r in rows] == [row["id"]]
    assert all(r["kind"] == "desktop" for r in rows)

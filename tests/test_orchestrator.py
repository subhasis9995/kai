import json

import pytest

from kai.coder import NeedsApproval
from kai.orchestrator import Orchestrator, parse_plan
from kai.skills import SkillLibrary
from kai.store import Store


class Script:
    """Fake LLM: returns responses by prompt prefix; records calls."""

    def __init__(self, **by_kind):
        self.by_kind, self.calls = by_kind, []

    def __call__(self, kind, prompt):
        self.calls.append((kind, prompt))
        r = self.by_kind[kind]
        return r.pop(0) if isinstance(r, list) else r


class Sent(list):
    def __call__(self, channel, sender, text):
        self.append((channel, sender, text))


@pytest.fixture
def env(tmp_path):
    st = Store(tmp_path / "k.db")
    lib = SkillLibrary(tmp_path)
    return st, lib, tmp_path


def make(env, llm, executor, max_fix=2, crash_after=None):
    st, lib, tmp = env
    sent = Sent()
    return Orchestrator(st, lib, llm, executor, sent, root=tmp, max_fix=max_fix), sent


def test_parse_plan():
    assert parse_plan("1. a\n2) b\n- c\nnoise") == ["a", "b", "c"]


def test_happy_path_replies_to_origin_channel(env):
    st = env[0]
    llm = Script(plan="1. one\n2. two", review="PASS", summary="all done",
                 reflect=json.dumps({"lesson": "l", "skill": None, "draft": None}))
    ran = []
    o, sent = make(env, llm, lambda tid, step, ctx: ran.append(step) or f"out-{step}")
    tid = st.create_task("telegram", "42", "do it")
    o.run(tid)
    t = st.get_task(tid)
    assert t["status"] == "Done" and t["result"] == "all done"
    assert ran == ["one", "two"]
    assert sent == [("telegram", "42", "all done")]
    assert [r["agent"] for r in st.get_trace(tid)][:1] == ["planner"]


def test_review_fix_loop_then_pass(env):
    st = env[0]
    llm = Script(plan="1. build", review=["FIX: contrast low", "PASS"], summary="ok",
                 reflect=json.dumps({"lesson": "l", "skill": None, "draft": None}))
    steps = []
    o, _ = make(env, llm, lambda tid, step, ctx: steps.append(step) or "o")
    tid = st.create_task("cli", "me", "x")
    o.run(tid)
    assert st.get_task(tid)["status"] == "Done"
    assert steps == ["build", "fix: contrast low"]


def test_fix_loop_bounded_fails(env):
    st = env[0]
    llm = Script(plan="1. build", review="FIX: still bad", summary="s",
                 reflect=json.dumps({"lesson": "l", "skill": None, "draft": None}))
    o, sent = make(env, llm, lambda *a: "o", max_fix=2)
    tid = st.create_task("cli", "me", "x")
    o.run(tid)
    assert st.get_task(tid)["status"] == "Failed"
    assert sent and "failed" in sent[0][2].lower()


def test_resume_after_crash_skips_done_steps(env):
    st = env[0]
    llm = Script(plan="1. a\n2. b\n3. c", review="PASS", summary="fin",
                 reflect=json.dumps({"lesson": "l", "skill": None, "draft": None}))
    ran = []

    def exe(tid, step, ctx):
        ran.append(step)
        if step == "b" and ran.count("b") == 1:
            raise KeyboardInterrupt  # simulated hard stop
        return "o"

    o, _ = make(env, llm, exe)
    tid = st.create_task("cli", "me", "x")
    with pytest.raises(KeyboardInterrupt):
        o.run(tid)
    assert st.get_task(tid)["status"] == "Running"
    plan_calls = sum(1 for k, _ in llm.calls if k == "plan")
    o.run(tid)  # resume
    assert ran == ["a", "b", "b", "c"]  # a not repeated
    assert sum(1 for k, _ in llm.calls if k == "plan") == plan_calls  # no re-plan
    assert st.get_task(tid)["status"] == "Done"


def test_resume_all_incomplete(env):
    st = env[0]
    llm = Script(plan="1. a", review="PASS", summary="s",
                 reflect=json.dumps({"lesson": "l", "skill": None, "draft": None}))
    o, _ = make(env, llm, lambda *a: "o")
    t1 = st.create_task("cli", "me", "x")
    st.transition(t1, "Planning")
    st.set_plan(t1, ["a"])
    st.transition(t1, "Running")
    assert o.resume_all() == [t1]
    assert st.get_task(t1)["status"] == "Done"


def test_needs_approval_pauses_task(env):
    st = env[0]
    llm = Script(plan="1. deploy prod", review="PASS", summary="s",
                 reflect=json.dumps({"lesson": "l", "skill": None, "draft": None}))

    def exe(tid, step, ctx):
        raise NeedsApproval(step)

    o, _ = make(env, llm, exe)
    tid = st.create_task("cli", "me", "x")
    o.run(tid)
    assert st.get_task(tid)["status"] == "AwaitingApproval"


def test_reflector_writes_lesson_and_draft_skill(env):
    st, lib, tmp = env
    refl = json.dumps({"lesson": "start emulator first", "skill": None,
                       "draft": {"name": "android-dark-mode", "description": "dark mode for android",
                                 "body": "# steps\n1. x"}})
    llm = Script(plan="1. a", review="PASS", summary="s", reflect=refl)
    o, _ = make(env, llm, lambda *a: "o")
    tid = st.create_task("cli", "me", "x")
    o.run(tid)
    assert st.conn.execute("select count(*) from lesson").fetchone()[0] == 1
    meta = json.loads((tmp / "skills/android-dark-mode/meta.json").read_text(encoding="utf-8"))
    assert meta["status"] == "draft"
    assert st.conn.execute("select kind,status from approval").fetchone()["kind"] == "skill"
    assert lib.list_skills("dark mode android") == []  # drafts never surface


def test_skill_context_passed_to_planner(env):
    st, lib, tmp = env
    d = tmp / "skills/python-tdd"
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text("---\nname: python-tdd\ndescription: python tdd pytest\n---\nSTEPS-MARKER", encoding="utf-8")
    (d / "meta.json").write_text(json.dumps({"version": 1, "status": "active", "uses": 0, "success_rate": 0.0, "source": "x"}), encoding="utf-8")
    llm = Script(plan="1. a", review="PASS", summary="s",
                 reflect=json.dumps({"lesson": "l", "skill": "python-tdd", "draft": None}))
    o, _ = make(env, llm, lambda *a: "o")
    tid = st.create_task("cli", "me", "write python tdd pytest code")
    o.run(tid)
    assert "STEPS-MARKER" in llm.calls[0][1]
    assert json.loads((d / "meta.json").read_text(encoding="utf-8"))["uses"] == 1


def test_app_task_without_platform_or_purpose_fails_fast_without_model_calls(env):
    st = env[0]
    llm = Script(plan="1. one", review="PASS", summary="x", reflect=json.dumps({"lesson": "l", "skill": None, "draft": None}))
    o, sent = make(env, llm, lambda tid, step, ctx: "out")
    tid = st.create_task("web", "me", "Create a app")
    o.run(tid)
    t = st.get_task(tid)
    assert t["status"] == "Failed" and "platform" in t["result"] and "what the app should do" in t["result"]
    assert not [c for c in llm.calls if c[0] == "plan"]


def test_app_task_with_details_is_planned(env):
    st = env[0]
    llm = Script(plan="1. one", review="PASS", summary="x", reflect=json.dumps({"lesson": "l", "skill": None, "draft": None}))
    o, _ = make(env, llm, lambda tid, step, ctx: "out")
    tid = st.create_task("web", "me", "Create a app\nDetails given by the user:\n- What platform? Answer: android app\n- What for? Answer: a habit tracker")
    o.run(tid)
    assert st.get_task(tid)["status"] == "Done"


def test_empty_diff_after_a_fix_stops_early(env):
    st, lib, tmp = env
    llm = Script(plan="1. one", review=["FIX: nothing built", "FIX: still nothing", "PASS"], summary="x",
                 reflect=json.dumps({"lesson": "l", "skill": None, "draft": None}))
    o = Orchestrator(st, lib, llm, lambda tid, step, ctx: "out", Sent(), root=tmp, max_fix=5,
                     evidence=lambda tid: "## DIFF STAT\n\n\n## DIFF\n\n\n## TEST OUTPUT\nno tests ran")
    tid = st.create_task("web", "me", "refactor the parser")
    o.run(tid)
    t = st.get_task(tid)
    assert t["status"] == "Failed" and "no changes were produced after 1 fix" in t["result"]
    assert len([c for c in llm.calls if c[0] == "review"]) == 2


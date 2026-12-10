import json

from kai.orchestrator import Orchestrator, parse_weighted_plan
from kai.skills import SkillLibrary
from kai.store import Store


def test_parse_weighted_json_and_fence():
    txt = "```json\n" + json.dumps([{"step": "write code", "weight": "heavy"},
                                    {"step": "format reply", "weight": "soft"}]) + "\n```"
    assert parse_weighted_plan(txt) == [{"step": "write code", "weight": "heavy"},
                                        {"step": "format reply", "weight": "soft"}]


def test_invalid_weight_defaults_heavy():
    assert parse_weighted_plan('[{"step":"a","weight":"medium"},{"step":"b"}]') == [
        {"step": "a", "weight": "heavy"}, {"step": "b", "weight": "heavy"}]


def test_numbered_fallback_all_heavy():
    assert parse_weighted_plan("1. a\n2. b") == [{"step": "a", "weight": "heavy"}, {"step": "b", "weight": "heavy"}]


def test_garbage_returns_empty():
    assert parse_weighted_plan("no steps here") == []


class Script:
    def __init__(self, **k):
        self.k, self.calls = k, []

    def __call__(self, kind, prompt):
        self.calls.append((kind, prompt))
        r = self.k[kind]
        return r.pop(0) if isinstance(r, list) else r


def orch(tmp_path, llm, heavy, soft=None, evidence=None):
    st = Store(tmp_path / "k.db")
    o = Orchestrator(st, SkillLibrary(tmp_path), llm, heavy, lambda *a: None, root=tmp_path,
                     soft_executor=soft, evidence=evidence)
    return st, o


REFL = json.dumps({"lesson": None, "skill": None, "draft": None})


def test_dispatch_routes_by_weight(tmp_path):
    plan = json.dumps([{"step": "write code", "weight": "heavy"}, {"step": "tidy note", "weight": "soft"}])
    llm = Script(plan=plan, review="PASS", summary="s", reflect=REFL)
    h, s = [], []
    st, o = orch(tmp_path, llm, lambda t, step, c: h.append(step) or "h", lambda t, step, c: s.append(step) or "s")
    tid = st.create_task("cli", "me", "x")
    o.run(tid)
    assert h == ["write code"] and s == ["tidy note"]
    routes = [r["action"] for r in st.get_trace(tid) if (r["action"] or "").startswith("route:")]
    assert routes == ["route:heavy:write code", "route:soft:tidy note"]


def test_soft_without_soft_executor_goes_heavy(tmp_path):
    llm = Script(plan='[{"step":"a","weight":"soft"}]', review="PASS", summary="s", reflect=REFL)
    h = []
    st, o = orch(tmp_path, llm, lambda t, step, c: h.append(step) or "h")
    o.run(st.create_task("cli", "me", "x"))
    assert h == ["a"]


def test_planner_retries_once_on_garbage(tmp_path):
    llm = Script(plan=["garbage", '[{"step":"a","weight":"heavy"}]'], review="PASS", summary="s", reflect=REFL)
    st, o = orch(tmp_path, llm, lambda *a: "o")
    tid = st.create_task("cli", "me", "x")
    o.run(tid)
    assert st.get_task(tid)["status"] == "Done"
    assert sum(1 for k, _ in llm.calls if k == "plan") == 2


def test_planner_double_garbage_fails(tmp_path):
    llm = Script(plan="nope", review="PASS", summary="s", reflect=REFL)
    st, o = orch(tmp_path, llm, lambda *a: "o")
    tid = st.create_task("cli", "me", "x")
    o.run(tid)
    assert st.get_task(tid)["status"] == "Failed"


def test_review_prompt_contains_evidence(tmp_path):
    llm = Script(plan='[{"step":"a","weight":"heavy"}]', review="PASS", summary="s", reflect=REFL)
    st, o = orch(tmp_path, llm, lambda *a: "o", evidence=lambda tid: "DIFF-MARKER pytest 3 passed")
    o.run(st.create_task("cli", "me", "x"))
    review_prompt = [p for k, p in llm.calls if k == "review"][0]
    assert "DIFF-MARKER" in review_prompt


def test_tokens_accounted_from_llm(tmp_path):
    class L(Script):
        last_tokens = 0
        def __call__(self, kind, prompt):
            self.last_tokens = 10
            return super().__call__(kind, prompt)
    llm = L(plan='[{"step":"a","weight":"heavy"}]', review="PASS", summary="s", reflect=REFL)
    st, o = orch(tmp_path, llm, lambda *a: "o")
    tid = st.create_task("cli", "me", "x")
    o.run(tid)
    assert st.get_task(tid)["cloud_tokens"] == 40  # plan, review, summary, reflect


def test_summary_prompt_includes_reviewer_verdict(tmp_path):
    llm = Script(plan='[{"step":"a","weight":"heavy"}]', review="PASS. 1 passed in 0.02s", summary="s", reflect=REFL)
    st, o = orch(tmp_path, llm, lambda *a: "o")
    o.run(st.create_task("cli", "me", "x"))
    assert "1 passed" in [p for k, p in llm.calls if k == "summary"][0]

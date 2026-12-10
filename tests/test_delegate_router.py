"""PX-13 / X-D8: deterministic heavy-task pre-filter + local-model classify; suggests, auto only when the user opted in."""
import json

from kai.delegate_router import Router
from kai.store import Store


def make(tmp_path, reply=None, settings=None):
    st = Store(tmp_path / "d.db")
    for k, v in (settings or {}).items():
        st.set_setting(k, v)
    calls = []

    def ask(kind, prompt):
        calls.append((kind, prompt))
        return reply if reply is not None else "{}"
    return Router(st, ask=ask), calls


def test_small_talk_and_short_questions_are_never_heavy_and_cost_no_model_call(tmp_path):
    r, calls = make(tmp_path)
    for text in ("hi", "what time is it in Tokyo?", "remind me to call mum"):
        d = r.decide(text)
        assert d["action"] == "none" and d["heavy"] is False
    assert calls == []


def test_obvious_repo_wide_work_is_heavy_by_rule_alone_and_only_suggested(tmp_path):
    r, calls = make(tmp_path)
    d = r.decide("Refactor the auth module across the whole repo and update all the tests")
    assert d["heavy"] and d["category"] == "code" and d["action"] == "suggest"
    assert d["est_usd"] > 0 and "Claude Code" in d["message"] and "$" in d["message"]
    assert calls == []  # the rule was decisive: no local model call


def test_ambiguous_requests_ask_the_local_model(tmp_path):
    reply = json.dumps({"heavy": True, "category": "research", "confidence": 0.8})
    r, calls = make(tmp_path, reply=reply)
    d = r.decide("Go through the codebase and tell me where we handle retries and why it differs between services")
    assert len(calls) == 1 and calls[0][0] == "classify"
    assert d["heavy"] and d["category"] == "research" and d["action"] == "suggest"


def test_low_confidence_or_garbage_from_the_model_means_no_suggestion(tmp_path):
    for n, reply in enumerate(("not json", json.dumps({"heavy": True, "category": "code", "confidence": 0.3}))):
        (tmp_path / str(n)).mkdir()
        r, _ = make(tmp_path / str(n), reply=reply)
        assert r.decide("Go through the codebase and tell me where we handle retries")["action"] == "none"


def test_auto_delegate_only_for_categories_the_user_enabled(tmp_path):
    r, _ = make(tmp_path, settings={"delegate.auto.code": True})
    assert r.decide("Refactor the auth module across the whole repo")["action"] == "auto"
    (tmp_path / "b").mkdir()
    r2, _ = make(tmp_path / "b", settings={"delegate.auto.research": True})
    assert r2.decide("Refactor the auth module across the whole repo")["action"] == "suggest"


def test_router_can_be_switched_off(tmp_path):
    r, _ = make(tmp_path, settings={"delegate.router": False})
    assert r.decide("Refactor the auth module across the whole repo")["action"] == "none"


def test_model_failure_degrades_to_no_suggestion(tmp_path):
    st = Store(tmp_path / "e.db")

    def boom(kind, prompt):
        raise RuntimeError("ollama down")
    assert Router(st, ask=boom).decide("Go through the codebase and tell me where we handle retries")["action"] == "none"

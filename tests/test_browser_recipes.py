import json
from types import SimpleNamespace

import pytest

from kai.audit import Audit
from kai.browser.fixtures import FixtureSite
from kai.browser.recipes import Recipes, build_recipe, fill, find_target
from kai.browser.service import build_browser
from kai.errors import NotFound, Validation
from kai.events import EventBus
from kai.hands import build_hands
from kai.notify import Notifier
from kai.store import Store
from kai.vault import MemoryBackend

TRACE = [
    {"tool": "browser_open", "args": {"url": "http://x/form"}, "status": "ok"},
    {"tool": "browser_snapshot", "args": {}, "status": "ok"},
    {"tool": "browser_type", "args": {"ref": "e2", "text": "Ada"}, "status": "ok", "target": {"role": "textbox", "name": "Your name"}},
    {"tool": "browser_click", "args": {"ref": "e9"}, "status": "review", "target": {"role": "button", "name": "Send message"}},
    {"tool": "browser_click", "args": {"ref": "e9"}, "status": "ok", "target": {"role": "button", "name": "Send message"}},
]


def test_build_recipe_keeps_ok_replayable_steps_and_parametrises():
    steps = build_recipe(TRACE, {"who": "Ada"})
    assert [s["tool"] for s in steps] == ["browser_open", "browser_type", "browser_click"]
    assert steps[1] == {"tool": "browser_type", "args": {"text": "{who}"}, "target": {"role": "textbox", "name": "Your name", "selector": 'textbox "Your name"'}}
    assert "ref" not in json.dumps(steps)


def test_build_recipe_rejects_empty_and_untargeted():
    with pytest.raises(Validation):
        build_recipe([{"tool": "browser_snapshot", "args": {}, "status": "ok"}])
    with pytest.raises(Validation):
        build_recipe([{"tool": "browser_click", "args": {"ref": "e1"}, "status": "ok"}])


def test_fill_and_find_target():
    assert fill("hi {who}", {"who": "Bo"}) == "hi Bo"
    with pytest.raises(Validation):
        fill("{missing}", {})
    els = [{"ref": "e1", "role": "button", "name": "Send message"}, {"ref": "e2", "role": "link", "name": "Send message"},
           {"ref": "e3", "role": "textbox", "name": "Your name"}]
    assert find_target(els, {"role": "button", "name": "Send message"})["ref"] == "e1"
    assert find_target(els, {"role": "textbox", "name": "your name"})["ref"] == "e3"        # case-insensitive
    assert find_target(els, {"role": "button", "name": "Send"})["ref"] == "e1"               # partial
    assert find_target(els, {"role": "button", "name": "Pay"}) is None


def test_recipes_versioning_and_validation(tmp_path):
    r = Recipes(Store(tmp_path / "d.db"))
    steps = [{"tool": "browser_open", "args": {"url": "http://x"}}]
    assert r.save("form-filler", steps)["version"] == 1
    assert r.save("form-filler", steps, ["n"])["version"] == 2
    assert r.versions("form-filler") == [1, 2] and r.get("form-filler", 1)["params"] == []
    assert [x["name"] for x in r.list()] == ["form-filler"]
    with pytest.raises(Validation):
        r.save("Bad Name!", steps)
    with pytest.raises(NotFound):
        r.get("nope")


# ------------------------------------------------------------------ real browser
pytest.importorskip("playwright.async_api")


def J(tool=None, args=None, final=None):
    return json.dumps({"final": final} if final is not None else {"tool": tool, "args": args or {}})


@pytest.fixture(scope="module")
def site():
    s = FixtureSite().start()
    yield s
    s.stop()


@pytest.fixture
def b(tmp_path, site):
    site.state["posts"].clear()
    st = Store(tmp_path / "d.db")
    audit = Audit(st)
    hands = build_hands(st, audit, tmp_path / "v.json")
    hands.vault.b = MemoryBackend()
    hands.grants.allow("127.0.0.1", "read")
    hands.grants.allow("127.0.0.1", "interact")
    svc = SimpleNamespace(cfg=SimpleNamespace(home=tmp_path), st=st, audit=audit, bus=EventBus(), notifier=Notifier(audit),
                          hands=hands, llm=None)
    br = build_browser(svc, tmp_path / "br", run_async=False, ask_local=lambda k, p: "")
    br.hands = hands
    try:
        br.manager.close(br.manager.open("")["id"])
    except Exception as e:  # noqa: BLE001
        br.manager.close_all()
        pytest.skip(f"no usable browser: {e}")
    yield br
    br.manager.close_all()


def _record_form_run(b, site):
    n = {"i": 0}

    def ask(kind, prompt):
        n["i"] += 1
        if n["i"] == 1:
            return J("browser_open", {"url": site.base + "/form"})
        if n["i"] == 2:
            return J("browser_snapshot")
        ref = lambda label: next(ln.split("]")[0][1:] for ln in prompt.splitlines() if label in ln)  # noqa: E731
        if n["i"] == 3:
            return J("browser_type", {"ref": ref('textbox "Your name"'), "text": "Ada"})
        if n["i"] == 4:
            return J("browser_click", {"ref": ref('button "Send message"')})
        return J(final="submitted")
    b.agent.local.ask = ask
    run = b.runs.start("fill the contact form as Ada")
    rv = b.runs.get(run["id"])
    assert rv["status"] == "awaiting_review"
    b.hands.executor.resolve(rv["review_id"], True)
    b.runs.resume(run["id"])
    return run["id"]


def test_record_run_then_replay_with_new_parameter(b, site):
    rid = _record_form_run(b, site)
    assert site.state["posts"][-1]["data"]["name"] == "Ada"
    run = b.runs.get(rid)
    assert run["status"] == "done" and any(t.get("target") for t in run["trace"])
    steps = build_recipe(run["trace"], {"who": "Ada"})
    saved = b.recipes.save("contact-form", steps, ["who"], "contact form", rid)
    assert saved["version"] == 1 and saved["params"] == ["who"]
    site.state["posts"].clear()
    b.manager.close(b.manager.default_session())
    res = b.replayer.run(b.recipes.get("contact-form"), {"who": "Grace"})
    assert res.status == "awaiting_review" and site.state["posts"] == []        # the submit click still needs approval
    b.hands.executor.resolve(res.review_id, True)
    assert site.state["posts"][-1]["data"]["name"] == "Grace"
    with pytest.raises(Validation):
        b.replayer.run(b.recipes.get("contact-form"), {})                         # missing parameter


def test_replay_reports_drift_when_page_changed(b, site):
    steps = [{"tool": "browser_open", "args": {"url": site.base + "/price"}},
             {"tool": "browser_click", "args": {}, "target": {"role": "button", "name": "Buy it now"}}]
    rec = b.recipes.save("drifty", steps, [])
    res = b.replayer.run(rec, {})
    assert res.status == "drift" and res.index == 1 and "Buy it now" in res.detail


def test_recipe_api_roundtrip(b, site):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from kai.browser_api import make_browser_api
    from kai.errors import install_handlers
    from kai.runtime import lifespan
    rid = _record_form_run(b, site)
    b.manager.close_all()
    app = FastAPI(lifespan=lifespan)
    install_handlers(app)
    app.include_router(make_browser_api(b, b.hands.executor.audit))
    with TestClient(app) as c:
        r = c.post(f"/api/browser/runs/{rid}/recipe", json={"name": "contact-form", "params": {"who": "Ada"}}).json()
        assert r["name"] == "contact-form" and [s["tool"] for s in r["steps"]][0] == "browser_open"
        assert c.get("/api/browser/recipes").json()["recipes"][0]["name"] == "contact-form"
        assert c.post(f"/api/browser/runs/{rid}/recipe", json={"name": "Bad Name"}).status_code == 400
        out = c.post("/api/browser/recipes/contact-form/run", json={"params": {"who": "Lin"}}).json()
        assert out["status"] == "awaiting_review" and out["review_id"]
        b.manager.close_all()


# ---- PX-28 / X-B9: tab ops, tree selectors, drifted step report ---------------------------------------------------------
def test_build_recipe_keeps_tab_and_history_steps_and_hover_needs_a_target():
    trace = [
        {"tool": "browser_open", "args": {"url": "http://x/"}, "status": "ok"},
        {"tool": "browser_tab_new", "args": {"url": "http://x/price", "session_id": "s"}, "status": "ok"},
        {"tool": "browser_tab_switch", "args": {"tab_id": "t1"}, "status": "ok"},
        {"tool": "browser_back", "args": {}, "status": "ok"},
        {"tool": "browser_tab_close", "args": {"tab_id": "t2"}, "status": "ok"},
        {"tool": "browser_hover", "args": {"ref": "e3"}, "status": "ok", "target": {"role": "button", "name": "Menu"}},
        {"tool": "browser_tabs_list", "args": {}, "status": "ok"},   # observation only: not recorded
    ]
    steps = build_recipe(trace)
    assert [s["tool"] for s in steps] == ["browser_open", "browser_tab_new", "browser_tab_switch", "browser_back",
                                          "browser_tab_close", "browser_hover"]
    assert "session_id" not in steps[1]["args"] and steps[5]["target"] == {"role": "button", "name": "Menu", "selector": 'button "Menu"'}
    with pytest.raises(Validation):
        build_recipe([{"tool": "browser_hover", "args": {"ref": "e3"}, "status": "ok"}])


def test_targets_are_stored_as_tree_selectors_and_hand_written_ones_parse():
    from kai.browser.recipes import parse_selector
    steps = build_recipe([{"tool": "browser_click", "args": {"ref": "e1"}, "status": "ok", "target": {"role": "link", "name": "Contact form"}}])
    assert steps[0]["target"]["selector"] == 'link "Contact form"'
    assert parse_selector('textbox "Your name"') == {"role": "textbox", "name": "Your name"}
    assert parse_selector('button') == {"role": "button", "name": ""}
    with pytest.raises(Validation):
        parse_selector('')


def test_replay_runs_tab_steps_and_a_selector_only_target(b, site):
    steps = [{"tool": "browser_open", "args": {"url": site.base + "/"}},
             {"tool": "browser_tab_new", "args": {"url": site.base + "/price"}},
             {"tool": "browser_back", "args": {}},          # nothing earlier in the new tab: a harmless note
             {"tool": "browser_tab_switch", "args": {"tab_id": "t1"}},
             {"tool": "browser_click", "args": {}, "target": {"selector": 'link "Contact form"'}}]
    b.hands.grants.allow("127.0.0.1", "interact")
    res = b.replayer.run(b.recipes.save("tabs", steps, []), {})
    assert res.status == "done", (res.status, res.detail)
    assert "Contact" in b.manager.read(b.manager.default_session())["title"]


def test_drift_report_names_the_step_and_the_closest_candidates(b, site):
    steps = [{"tool": "browser_open", "args": {"url": site.base + "/form"}},
             {"tool": "browser_click", "args": {}, "target": {"role": "button", "name": "Submit order"}}]
    res = b.replayer.run(b.recipes.save("drift2", steps, []), {})
    assert res.status == "drift" and res.index == 1
    d = res.drift
    assert d["index"] == 1 and d["tool"] == "browser_click" and d["wanted"] == 'button "Submit order"'
    assert 'button "Send message"' in d["candidates"] and len(d["candidates"]) <= 5

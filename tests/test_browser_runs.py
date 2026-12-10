import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kai.audit import Audit
from kai.browser.fixtures import FixtureSite
from kai.browser.service import build_browser
from kai.browser_api import make_browser_api
from kai.errors import install_handlers
from kai.events import EventBus
from kai.hands import build_hands
from kai.notify import Notifier
from kai.store import Store
from kai.vault import MemoryBackend

pytest.importorskip("playwright.async_api")


def J(tool=None, args=None, final=None):
    return json.dumps({"final": final} if final is not None else {"tool": tool, "args": args or {}})


@pytest.fixture(scope="module")
def site():
    s = FixtureSite().start()
    yield s
    s.stop()


def make(tmp_path, replies, site, run_async=False):
    site.state["posts"].clear()
    st = Store(tmp_path / "d.db")
    audit = Audit(st)
    hands = build_hands(st, audit, tmp_path / "v.json")
    hands.vault.b = MemoryBackend()
    hands.grants.allow("127.0.0.1", "read")      # lets the browser reach the local fixture site
    hands.grants.allow("127.0.0.1", "interact")
    notes = []
    notifier = Notifier(audit)
    notifier.add("test", notes.append)
    svc = SimpleNamespace(cfg=SimpleNamespace(home=tmp_path), st=st, audit=audit, bus=EventBus(), notifier=notifier,
                          hands=hands, llm=None)
    it = iter(replies)
    b = build_browser(svc, tmp_path / "br", run_async=run_async, ask_local=lambda k, p: next(it))
    b.svc, b.notes, b.hands = svc, notes, hands
    return b


@pytest.fixture
def cleanup():
    items = []
    yield items
    for b in items:
        b.manager.close_all()


def skip_if_no_browser(b):
    try:
        b.manager.close(b.manager.open("")["id"])
        b.manager.close_all()
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"no usable browser: {e}")


def test_run_completes_and_is_persisted(tmp_path, site, cleanup):
    b = make(tmp_path, [J("browser_open", {"url": site.base + "/price"}), J("browser_read"), J(final="It costs $19.99")], site)
    cleanup.append(b)
    skip_if_no_browser(b)
    run = b.runs.start("what is the price?")
    got = b.runs.get(run["id"])
    assert got["status"] == "done" and "19.99" in got["final"] and got["steps"] == 2 and got["tainted"] == 1
    assert any("Price: $19.99" in h for h in got["history"])
    assert b.runs.list()[0]["id"] == run["id"]
    types = [e["type"] for e in b.svc.bus.recent()]
    assert "browser" in types and "browser_step" in types


def test_review_then_resume_after_approval(tmp_path, site, cleanup):
    replies = [J("browser_open", {"url": site.base + "/form"}), J("browser_snapshot")]
    b = make(tmp_path, replies, site)
    cleanup.append(b)
    skip_if_no_browser(b)
    state = {"n": 0}
    orig = iter(replies)

    def ask(kind, prompt):
        state["n"] += 1
        if state["n"] <= 2:
            return next(orig)
        if state["n"] == 3:
            ref = next(ln.split("]")[0][1:] for ln in prompt.splitlines() if 'button "Send message"' in ln)
            return J("browser_click", {"ref": ref})
        assert "user approved" in prompt  # caveman-compressed history drops the article ("the user approved" -> "user approved")
        return J(final="Sent it.")
    b.agent.local.ask = ask
    run = b.runs.start("send the contact form")
    r = b.runs.get(run["id"])
    assert r["status"] == "awaiting_review" and r["review_id"] and site.state["posts"] == []
    assert any(n["kind"] == "needs_you" for n in b.notes)
    from kai.errors import Conflict
    with pytest.raises(Conflict):
        b.runs.resume(run["id"])  # review still pending
    b.hands.executor.resolve(r["review_id"], True)
    assert site.state["posts"]
    b.runs.resume(run["id"])
    assert b.runs.get(run["id"])["status"] == "done"


def test_rejected_review_tells_agent_not_to_retry(tmp_path, site, cleanup):
    b = make(tmp_path, [], site)
    cleanup.append(b)
    skip_if_no_browser(b)
    n = {"i": 0}

    def ask(kind, prompt):
        n["i"] += 1
        if n["i"] == 1:
            return J("browser_open", {"url": site.base + "/form"})
        if n["i"] == 2:
            return J("browser_snapshot")
        if n["i"] == 3:
            ref = next(ln.split("]")[0][1:] for ln in prompt.splitlines() if 'button "Send message"' in ln)
            return J("browser_click", {"ref": ref})
        assert "did not approve" in prompt
        return J(final="Okay, I did not send it.")
    b.agent.local.ask = ask
    run = b.runs.start("send")
    b.hands.executor.resolve(b.runs.get(run["id"])["review_id"], False)
    b.runs.resume(run["id"])
    assert b.runs.get(run["id"])["status"] == "done" and site.state["posts"] == []


def test_needs_user_handoff_then_resume_with_note(tmp_path, site, cleanup):
    b = make(tmp_path, [J("browser_open", {"url": site.base + "/captcha"}),
                        J("request_user", {"reason": "please solve the captcha", "kind": "captcha"})], site)
    cleanup.append(b)
    skip_if_no_browser(b)
    run = b.runs.start("open the page")
    r = b.runs.get(run["id"])
    assert r["status"] == "needs_user" and "captcha" in r["reason"]
    assert any(n["title"] == "Browser needs you" for n in b.notes)
    seen = []
    b.agent.local.ask = lambda k, p: (seen.append(p), J(final="Thanks, continuing."))[1]
    b.runs.resume(run["id"], "solved")
    # caveman-compressed history drops the article ("finished the step" -> "finished step")
    assert b.runs.get(run["id"])["status"] == "done" and ("finished step" in seen[0] or "finished the step" in seen[0]) and "solved" in seen[0]


def test_takeover_pauses_agent_and_release_resumes(tmp_path, site, cleanup):
    b = make(tmp_path, [J("browser_open", {"url": site.base + "/"})], site)
    cleanup.append(b)
    skip_if_no_browser(b)
    sid = b.manager.open(site.base + "/")["id"]
    b.gate.takeover.add(sid)
    b.agent.local.ask = lambda k, p: J(final="done after takeover")
    run = b.runs.start("look", session_id=sid)
    assert b.runs.get(run["id"])["status"] == "paused"
    b.runs.release_takeover(sid)
    assert b.runs.get(run["id"])["status"] == "done"


def test_start_with_existing_session_tells_agent_not_to_open_a_new_one(tmp_path, site, cleanup):
    b = make(tmp_path, [], site)
    cleanup.append(b)
    skip_if_no_browser(b)
    sid = b.manager.open(site.base + "/price")["id"]
    seen = []

    def ask(kind, prompt):
        seen.append(prompt)
        return J(final="already there")
    b.agent.local.ask = ask
    run = b.runs.start("look at the current page", session_id=sid)
    assert b.runs.get(run["id"])["status"] == "done"
    assert f"Opened session {sid}" in seen[0]  # the model was told a session is already open
    assert b.manager.list()[0]["id"] == sid   # and no second session was created for this run


def test_challenge_page_forces_needs_user_even_if_the_model_does_not_ask(tmp_path, site, cleanup):
    """The model is only asked (in the prompt) to hand off on a captcha; it can still choose to give up with
    `final` instead. The tools themselves must catch a known challenge page and force needs_user regardless."""
    b = make(tmp_path, [J("browser_open", {"url": site.base + "/captcha"}), J("browser_snapshot"),
                        J(final="I could not get past the verification page.")], site)
    cleanup.append(b)
    skip_if_no_browser(b)
    run = b.runs.start("open the captcha page")
    r = b.runs.get(run["id"])
    assert r["status"] == "needs_user"
    assert "verification" in r["reason"].lower() or "verify" in r["reason"].lower()


def test_hallucinated_ref_is_rejected_before_a_review_is_created(tmp_path, site, cleanup):
    """Seen in practice: the model passes ref="textarea" (a tag name, not a snapshot ref) straight into
    browser_type without ever snapshotting. That must fail immediately, before it burns a human approval on an
    action that is guaranteed to fail against a ref that was never real."""
    b = make(tmp_path, [], site)
    cleanup.append(b)
    skip_if_no_browser(b)
    n = {"i": 0}

    def ask(kind, prompt):
        n["i"] += 1
        if n["i"] == 1:
            return J("browser_open", {"url": site.base + "/form"})
        if n["i"] == 2:
            return J("browser_type", {"ref": "textarea", "text": "hi"})
        assert "no element with ref" in prompt
        return J(final="took the hint")
    b.agent.local.ask = ask
    run = b.runs.start("fill the form")
    r = b.runs.get(run["id"])
    assert r["status"] == "done" and r["trace"][1]["status"] == "error"


def test_open_without_session_id_reuses_the_most_recent_session(tmp_path, site, cleanup):
    """A model that forgets to pass session_id on a second browser_open must not silently spawn another session -
    that's exactly how the 3-session limit got exhausted in practice."""
    b = make(tmp_path, [J("browser_open", {"url": site.base + "/"}), J("browser_open", {"url": site.base + "/price"}),
                        J(final="ok")], site)
    cleanup.append(b)
    skip_if_no_browser(b)
    run = b.runs.start("go")
    assert b.runs.get(run["id"])["status"] == "done"
    assert len(b.manager.list()) == 1


def test_stalled_run_gets_one_automatic_retry_then_needs_a_click(tmp_path, site, cleanup):
    """stalled/max_steps are loop guards, not a decision for the human - the first time should resolve itself."""
    b = make(tmp_path, [], site)
    cleanup.append(b)
    skip_if_no_browser(b)
    calls = {"n": 0}

    def ask(kind, prompt):
        calls["n"] += 1
        if calls["n"] == 1:
            return J("browser_open", {"url": site.base + "/shop"})
        return J("browser_scroll", {"dy": 100}) if calls["n"] <= 4 else J(final="done after the automatic retry")
    b.agent.local.ask = ask
    run = b.runs.start("scroll around")
    r = b.runs.get(run["id"])
    assert r["status"] == "done" and "automatic retry" in r["final"] and r["auto_resumed"] == 1


def test_needs_user_run_gets_session_id_and_takeover_release_resumes_it(tmp_path, site, cleanup):
    """The agent opens its own session (no session_id passed to start); the run row must still end up linked to it
    so a human who takes control, solves the blocker (e.g. a captcha) and releases control is not stuck - they
    should not have to separately find the run and press Done."""
    b = make(tmp_path, [J("browser_open", {"url": site.base + "/captcha"}),
                        J("request_user", {"reason": "please solve the captcha", "kind": "captcha"})], site)
    cleanup.append(b)
    skip_if_no_browser(b)
    run = b.runs.start("open the page")
    r = b.runs.get(run["id"])
    assert r["status"] == "needs_user" and r["session_id"]  # backfilled from the run's own history
    b.agent.local.ask = lambda k, p: J(final="Thanks, continuing.")
    b.runs.release_takeover(r["session_id"])  # human took control on the Browser page and gave it back
    assert b.runs.get(run["id"])["status"] == "done"


def test_error_run_closes_its_dangling_session(tmp_path, site, cleanup):
    b = make(tmp_path, [], site)
    cleanup.append(b)
    skip_if_no_browser(b)
    n = {"i": 0}

    def ask(kind, prompt):
        n["i"] += 1
        return J("browser_open", {"url": site.base + "/price"}) if n["i"] == 1 else "not json"
    b.agent.local.ask = ask
    run = b.runs.start("go")
    assert b.runs.get(run["id"])["status"] == "error"
    assert b.manager.list() == []  # the session browser_open created must not be left parked


def test_cancel_and_kill_switch(tmp_path, site, cleanup):
    b = make(tmp_path, [], site)
    cleanup.append(b)
    skip_if_no_browser(b)
    b.hands.killswitch.pause("panic")
    b.agent.local.ask = lambda k, p: J(final="x")
    run = b.runs.start("g")
    assert b.runs.get(run["id"])["status"] == "paused"
    b.runs.cancel(run["id"])
    assert b.runs.get(run["id"])["status"] == "cancelled"


def test_api_screenshot_takeover_input_and_guard(tmp_path, site, cleanup):
    from kai.runtime import lifespan
    b = make(tmp_path, [J(final="ok")], site)
    cleanup.append(b)
    skip_if_no_browser(b)
    app = FastAPI(lifespan=lifespan)
    install_handlers(app)
    app.include_router(make_browser_api(b, b.svc.audit))
    with TestClient(app) as c:
        s = c.post("/api/browser/sessions", json={"url": site.base + "/price"}).json()
        sid = s["id"]
        shot = c.get(f"/api/browser/sessions/{sid}/screenshot")
        assert shot.status_code == 200 and shot.content[:2] == b"\xff\xd8"
        assert c.post(f"/api/browser/sessions/{sid}/input", json={"kind": "key", "key": "Tab"}).status_code == 400
        assert c.post(f"/api/browser/sessions/{sid}/takeover", json={"active": True}).json()["takeover"] == [sid]
        assert c.post(f"/api/browser/sessions/{sid}/input", json={"kind": "key", "key": "Tab"}).status_code == 200
        assert c.post(f"/api/browser/sessions/{sid}/input", json={"kind": "key", "key": "F12"}).status_code == 400
        assert c.post(f"/api/browser/sessions/{sid}/navigate", json={"url": "http://169.254.169.254/"}).status_code == 400
        snap = c.get(f"/api/browser/sessions/{sid}/snapshot").json()
        assert any(e["name"] == "Add to cart" for e in snap["elements"])
        e = next(e for e in snap["elements"] if e["name"] == "Add to cart")
        c.post(f"/api/browser/sessions/{sid}/input", json={"kind": "click", "x": e["x"] + e["w"] / 2, "y": e["y"] + e["h"] / 2})
        assert c.get("/api/browser/sessions").json()["sessions"][0]["title"] == "Added"   # the human's click reached the page
        assert c.post(f"/api/browser/sessions/{sid}/takeover", json={"active": False}).json()["takeover"] == []
        assert c.get("/api/browser/sessions").json()["sessions"][0]["id"] == sid
        assert c.delete(f"/api/browser/sessions/{sid}").json()["status"] == "closed"
        assert c.post("/api/browser/runs", json={"goal": " "}).status_code == 400
        b.manager.close_all()


# ---- PX-26 / X-B7: per-run Take control / Pause / Cancel --------------------------------------------------------------
def test_takeover_only_gates_the_run_that_uses_that_session():
    from kai.browser.runs import Gate, RunGate
    gate = Gate()
    gate.takeover.add("sess-A")
    assert RunGate(gate, lambda: False, session=lambda: "sess-A").paused is True
    assert RunGate(gate, lambda: False, session=lambda: "sess-B").paused is False
    # a run whose session is not known yet keeps the old, cautious behaviour: any takeover pauses it
    assert RunGate(gate, lambda: False, session=lambda: None).paused is True
    with pytest.raises(Exception, match="paused"):
        RunGate(gate, lambda: False, session=lambda: "sess-A").check()
    RunGate(gate, lambda: False, session=lambda: "sess-B").check()  # does not raise


def test_pause_stops_one_run_at_the_next_tool_boundary_and_resume_continues(tmp_path, site, cleanup):
    b = make(tmp_path, [], site)
    cleanup.append(b)
    skip_if_no_browser(b)
    replies = iter([J("browser_open", {"url": site.base + "/price"}), J(final="finished after resume")])

    def ask(kind, prompt):
        runs = b.runs.list()
        if runs and runs[0]["status"] == "running":
            b.runs.pause(runs[0]["id"])  # the user presses Pause while the model is thinking
        return next(replies)
    b.agent.local.ask = ask
    run = b.runs.start("look at the price")
    got = b.runs.get(run["id"])
    assert got["status"] == "paused" and got["steps"] == 1  # the open step ran, then it stopped
    b.agent.local.ask = lambda k, p: J(final="finished after resume")
    assert b.runs.resume(run["id"])["status"] == "done"  # resume clears the pause flag


def test_pause_of_a_finished_run_is_a_conflict(tmp_path, site, cleanup):
    from kai.errors import Conflict
    b = make(tmp_path, [J(final="nothing to do")], site)
    cleanup.append(b)
    skip_if_no_browser(b)
    run = b.runs.start("quick")
    with pytest.raises(Conflict):
        b.runs.pause(run["id"])


def test_api_pause_route_and_run_session_is_recorded_while_running(tmp_path, site, cleanup):
    b = make(tmp_path, [J("browser_open", {"url": site.base + "/price"}), J(final="ok")], site)
    cleanup.append(b)
    skip_if_no_browser(b)
    app = FastAPI()
    install_handlers(app)
    app.include_router(make_browser_api(b, b.svc.audit))
    run = b.runs.start("price")
    got = b.runs.get(run["id"])
    assert got["session_id"]  # linked to the session the agent opened
    with TestClient(app) as c:
        assert c.post(f"/api/browser/runs/{run['id']}/pause").status_code == 409  # already finished
        assert c.post("/api/browser/runs/nope/pause").status_code == 404


def test_finish_hook_hears_about_a_completed_run(tmp_path, site, cleanup):
    b = make(tmp_path, [J("browser_open", {"url": site.base + "/price"}), J("browser_read"), J(final="It costs $19.99")], site)
    cleanup.append(b)
    skip_if_no_browser(b)
    heard = []
    b.runs.on_finish = heard.append
    run = b.runs.start("what is the price?", origin="chat:abc")
    b.runs.join(run["id"])
    assert [(r["id"], r["status"], r["origin"]) for r in heard] == [(run["id"], "done", "chat:abc")]

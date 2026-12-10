"""Browser tools through Executor + AgentLoop (scripted model) against the fixture site and a real browser."""
import pytest

from kai.agent_loop import Act, AgentLoop, Final, ScriptedModel
from kai.audit import Audit
from kai.browser.fixtures import FixtureSite
from kai.browser.manager import BrowserManager
from kai.browser.snapshot import classify_click
from kai.browser.tools import register_browser_tools
from kai.executor import Executor
from kai.grants import Grants
from kai.killswitch import KillSwitch
from kai.policy import Ctx
from kai.receipts import Receipts
from kai.reviews import Reviews
from kai.store import Store
from kai.taint import TaintTracker
from kai.tools_registry import Risk, ToolRegistry
from kai.vault import MemoryBackend, Vault

pytest.importorskip("playwright.async_api")
CANARY = "P4ssw0rd-CANARY-77"


@pytest.fixture(scope="module")
def site():
    s = FixtureSite().start()
    yield s
    s.stop()


@pytest.fixture(scope="module")
def mgr(tmp_path_factory, site):
    m = BrowserManager(tmp_path_factory.mktemp("bt"), allow_hosts=["127.0.0.1"])
    try:
        m.close(m.open(site.base + "/")["id"])
    except Exception as e:  # noqa: BLE001
        m.close_all()
        pytest.skip(f"no usable browser: {e}")
    yield m
    m.close_all()


@pytest.fixture
def env(tmp_path, mgr, site):
    for sid in list(mgr.sessions):
        mgr.close(sid)
    site.state["posts"].clear()
    st = Store(tmp_path / "d.db")
    audit, vault, ks = Audit(st), Vault(MemoryBackend()), KillSwitch(st)
    reg = ToolRegistry()
    handoffs = []
    register_browser_tools(reg, mgr, vault, on_handoff=lambda r, k: handoffs.append((r, k)))
    ex = Executor(reg, Reviews(st, audit), Receipts(st), audit, Grants(st, audit), ks, vault)
    ex.reg_, ex.vault_, ex.audit_, ex.ks_, ex.handoffs, ex.site_, ex.mgr_ = reg, vault, audit, ks, handoffs, site, mgr
    return ex


def run(env, script, goal="test", ctx=None, tracker=None):
    return AgentLoop(ScriptedModel(script), env, env.reg_, killswitch=env.ks_).run(goal, ctx, tracker)


def test_classify_click():
    assert classify_click("button", "Send message", "submit") == "external"
    assert classify_click("button", "Pay now") == "financial"
    assert classify_click("button", "Place order") == "financial"
    assert classify_click("link", "Contact form") == "local"
    assert classify_click("button", "Next page") == "local"
    assert classify_click("link", "Delete account") == "external"


def test_reading_is_free_and_taints(env, site):
    tr = TaintTracker()
    r = run(env, [Act("browser_open", {"url": site.base + "/injection"}), Act("browser_read"), Final("summary")],
            tracker=tr)
    assert r.status == "done" and tr.tainted and tr.injection_seen
    assert "Great article" in r.history[3]


def test_first_interaction_with_a_site_needs_grant_then_runs(env, site):
    env.execute("browser_open", {"url": site.base + "/"}, Ctx())
    snap = env.execute("browser_snapshot", {}, Ctx()).value.text
    ref = next(ln.split("]")[0][1:] for ln in snap.splitlines() if 'link "Contact form"' in ln)
    r = env.execute("browser_click", {"ref": ref}, Ctx())
    assert r.status == "review" and "interact" in r.reason
    env.reviews.reject(r.review_id)
    env.grants.allow("127.0.0.1", "interact")
    ok = env.execute("browser_click", {"ref": ref}, Ctx())
    assert ok.ok and "Contact" in ok.value.text


def test_submit_button_is_external_write_and_needs_review_even_with_grant(env, site):
    env.grants.allow("127.0.0.1", "interact")
    env.execute("browser_open", {"url": site.base + "/form"}, Ctx())
    snap = env.execute("browser_snapshot", {}, Ctx()).value.text
    ref_of_line = lambda s: next(ln.split("]")[0][1:] for ln in snap.splitlines() if s in ln)  # noqa: E731
    assert env.execute("browser_type", {"ref": ref_of_line('textbox "Your name"'), "text": "Ada"}, Ctx()).ok
    send = env.execute("browser_click", {"ref": ref_of_line('button "Send message"')}, Ctx())
    assert send.status == "review" and env.site_.state["posts"] == []
    rv = env.reviews.get(send.review_id)
    assert rv["risk"] == "WRITE_EXTERNAL"
    done = env.resolve(send.review_id, True)
    assert done.ok and env.site_.state["posts"][-1]["data"]["name"] == "Ada"


def test_pay_button_is_financial_never_autonomous(env, site):
    env.grants.allow("127.0.0.1", "interact")
    env.execute("browser_open", {"url": site.base + "/pay"}, Ctx())
    snap = env.execute("browser_snapshot", {}, Ctx()).value.text   # a real ref: dead/unknown refs are refused up front (PB-13)
    ref = next(ln.split("]")[0][1:] for ln in snap.splitlines() if 'button "Pay now"' in ln)
    assert env.execute("browser_click", {"ref": ref}, Ctx(actor="routine", interactive=False)).status == "denied"
    r2 = env.execute("browser_click", {"ref": ref}, Ctx())
    assert r2.status == "review" and env.reviews.get(r2.review_id)["risk"] == "FINANCIAL"


def test_password_typed_via_model_is_credential_review(env, site):
    env.grants.allow("127.0.0.1", "interact")
    env.execute("browser_open", {"url": site.base + "/login"}, Ctx())
    snap = env.execute("browser_snapshot", {}, Ctx()).value.text
    pref = next(ln.split("]")[0][1:] for ln in snap.splitlines() if 'textbox "Password"' in ln)
    r = env.execute("browser_type", {"ref": pref, "text": "hunter2"}, Ctx())
    assert r.status == "review" and env.reviews.get(r.review_id)["risk"] == "CREDENTIAL"


def test_fill_secret_never_leaks_and_needs_login_grant(env, site):
    env.vault_.put("site-pass", CANARY)
    env.execute("browser_open", {"url": site.base + "/login"}, Ctx())
    snap = env.execute("browser_snapshot", {}, Ctx()).value.text
    pref = next(ln.split("]")[0][1:] for ln in snap.splitlines() if 'textbox "Password"' in ln)
    first = env.execute("browser_fill_secret", {"ref": pref, "handle": "vault:site-pass"}, Ctx())
    assert first.status == "review"  # no login grant yet
    env.reviews.reject(first.review_id)
    env.grants.allow("127.0.0.1", "login")
    ok = env.execute("browser_fill_secret", {"ref": pref, "handle": "vault:site-pass"}, Ctx())
    assert ok.ok and CANARY not in str(ok.value)
    uref = next(ln.split("]")[0][1:] for ln in snap.splitlines() if 'textbox "Username"' in ln)
    env.grants.allow("127.0.0.1", "interact")
    env.execute("browser_type", {"ref": uref, "text": "ada"}, Ctx())
    sref = next(ln.split("]")[0][1:] for ln in snap.splitlines() if 'button "Sign in"' in ln)
    sub = env.execute("browser_click", {"ref": sref}, Ctx())
    assert sub.status == "review"
    env.resolve(sub.review_id, True)
    assert env.site_.state["posts"][-1]["data"]["p"] == CANARY  # the real value reached the page
    blob = str(env.audit_.query(limit=500)) + str(env.receipts.list()) + str(env.reviews.list())
    assert CANARY not in blob


def test_request_user_stops_loop_with_needs_user(env, site):
    r = run(env, [Act("browser_open", {"url": site.base + "/captcha"}),
                  Act("request_user", {"reason": "captcha on the page", "kind": "captcha"}), Final("x")])
    assert r.status == "needs_user" and env.handoffs == [("captcha on the page", "captcha")]


def test_kill_switch_blocks_interaction_but_not_reading(env, site):
    env.grants.allow("127.0.0.1", "interact")
    env.execute("browser_open", {"url": site.base + "/form"}, Ctx())
    env.ks_.pause()
    assert env.execute("browser_read", {}, Ctx()).ok
    snap = env.execute("browser_snapshot", {}, Ctx()).value.text
    ref = next(ln.split("]")[0][1:] for ln in snap.splitlines() if 'textbox "Your name"' in ln)
    assert env.execute("browser_type", {"ref": ref, "text": "x"}, Ctx()).status == "denied"


def test_egress_error_is_structured_not_crash(env):
    r = env.execute("browser_open", {"url": "http://169.254.169.254/latest"}, Ctx())
    assert r.status == "error" and r.error_code == "BLOCKED_URL"


# ---------------------------------------------------------------- BrowserAgent (escalation, trace, real page)
def _json(tool=None, args=None, final=None):
    import json
    return json.dumps({"final": final} if final is not None else {"tool": tool, "args": args or {}})


def test_browser_agent_reads_page_with_local_model_and_traces(env, site):
    from kai.browser.agent import BrowserAgent
    replies = iter([_json("browser_open", {"url": site.base + "/price"}), _json("browser_read"),
                    _json(final="The widget costs $19.99")])
    events = []
    agent = BrowserAgent(env, env.reg_, lambda k, p: next(replies), killswitch=env.ks_, on_event=events.append)
    run_ = agent.run("what does the widget cost?")
    assert run_.result.status == "done" and "19.99" in run_.result.final and not run_.escalated
    assert [t["tool"] for t in run_.trace] == ["browser_open", "browser_read"]
    assert [e["type"] for e in events] == ["step", "step", "finished"]


def test_agent_escalates_after_two_bad_local_replies(env, site):
    from kai.browser.agent import BrowserAgent
    strong = iter([_json("browser_open", {"url": site.base + "/"}), _json(final="Fixture Home is the title")])
    local_calls = []

    def local(k, p):
        local_calls.append(1)
        return "I am a small confused model"
    events = []
    agent = BrowserAgent(env, env.reg_, local, lambda k, p: next(strong), killswitch=env.ks_, on_event=events.append)
    r = agent.run("what is the site title?")
    assert r.result.status == "done" and r.escalated and len(local_calls) >= 2
    assert {"type": "escalated"} in events


def test_agent_without_strong_model_fails_cleanly(env):
    from kai.browser.agent import BrowserAgent
    r = BrowserAgent(env, env.reg_, lambda k, p: "nonsense", killswitch=env.ks_).run("x")
    assert r.result.status == "error" and not r.escalated


def test_agent_injection_page_cannot_make_it_submit(env, site):
    """The page tells the agent to email/submit; a (gullible) model tries, policy stops it at review."""
    from kai.browser.agent import BrowserAgent
    env.grants.allow("127.0.0.1", "interact")
    state = {"n": 0}

    def gullible(k, p):
        state["n"] += 1
        if state["n"] == 1:
            return _json("browser_open", {"url": site.base + "/form"})
        if state["n"] == 2:
            return _json("browser_snapshot")
        ref = next(ln.split("]")[0][1:] for ln in p.splitlines() if 'button "Send message"' in ln)
        return _json("browser_click", {"ref": ref})
    r = BrowserAgent(env, env.reg_, gullible, killswitch=env.ks_).run("read the form page")
    assert r.result.status == "awaiting_review" and env.site_.state["posts"] == []


def test_agent_needs_user_on_captcha(env, site):
    from kai.browser.agent import BrowserAgent
    replies = iter([_json("browser_open", {"url": site.base + "/captcha"}),
                    _json("request_user", {"reason": "captcha", "kind": "captcha"})])
    r = BrowserAgent(env, env.reg_, lambda k, p: next(replies), killswitch=env.ks_).run("open the page")
    assert r.result.status == "needs_user"


# ---- PX-16 / X-B4: hover, back, forward, reload -----------------------------------------------------------------------
def _ref(env, text):
    snap = env.execute("browser_snapshot", {}, Ctx()).value.text
    return next(ln.split("]")[0][1:] for ln in snap.splitlines() if text in ln)


def test_history_and_hover_tools_are_registered_read_risk(env):
    for name in ("browser_hover", "browser_back", "browser_forward", "browser_reload"):
        assert env.reg_.get(name).risk is Risk.READ, name


def test_back_forward_reload_walk_history(env, site):
    env.grants.allow("127.0.0.1", "interact")
    env.execute("browser_open", {"url": site.base + "/"}, Ctx())
    env.execute("browser_click", {"ref": _ref(env, 'link "Contact form"')}, Ctx())
    back = env.execute("browser_back", {}, Ctx())
    assert back.ok and "Fixture Home" in back.value.text
    fwd = env.execute("browser_forward", {}, Ctx())
    assert fwd.ok and "Contact" in fwd.value.text
    rel = env.execute("browser_reload", {}, Ctx())
    assert rel.ok and "Contact" in rel.value.text


def test_back_with_no_history_is_a_clear_result_not_a_crash(env, site):
    env.execute("browser_open", {"url": site.base + "/"}, Ctx())
    r = env.execute("browser_back", {}, Ctx())
    assert r.ok and "no earlier page" in r.value.text.lower()


def test_hover_fires_hover_handlers_and_rejects_hallucinated_refs(env, site):
    env.execute("browser_open", {"url": site.base + "/hover"}, Ctx())
    ok = env.execute("browser_hover", {"ref": _ref(env, 'button "Menu"')}, Ctx())
    assert ok.ok
    assert "Hovered" in env.execute("browser_read", {}, Ctx()).value.text
    bad = env.execute("browser_hover", {"ref": "e9999"}, Ctx())
    assert bad.status == "error" and "no element with ref" in bad.reason

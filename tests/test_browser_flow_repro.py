"""PB-02 / BF-Q1: one reproduction per bug seen in the Amazon `/browse` run (analysis B-01..B-07), against the "shop" fixture.

All the repros in this file now pass: each fix task removed its strict-xfail marker (a strict xfail that starts passing is reported as a failure,
so a fix can never be forgotten). Unmarked tests pin behaviour that must NOT regress
(BF-Q3: purchases, passwords and POST forms stay reviewed)."""
import json
import re
import time
from types import SimpleNamespace

import pytest

from kai.audit import Audit
from kai.browser.fixtures import FixtureSite
from kai.browser.service import build_browser
from kai.errors import Conflict
from kai.events import EventBus
from kai.hands import build_hands
from kai.notify import Notifier
from kai.policy import Ctx
from kai.store import Store
from kai.tools_registry import Risk
from kai.vault import MemoryBackend

pytest.importorskip("playwright.async_api")


def J(tool=None, args=None, final=None):
    return json.dumps({"final": final} if final is not None else {"tool": tool, "args": args or {}})


@pytest.fixture(scope="module")
def site():
    s = FixtureSite().start()
    yield s
    s.stop()


@pytest.fixture
def cleanup():
    items = []
    yield items
    for b in items:
        b.manager.close_all()


class Flow(SimpleNamespace):
    pass


def make_flow(tmp_path, site, *, interact=False, max_steps=25, asks=None):
    """A real browser stack against the fixture. `interact=False` = the realistic first visit to a site (no grant yet)."""
    site.state["posts"].clear()
    site.state["hits"].clear()
    site.state["searches"] = []
    st = Store(tmp_path / "d.db")
    st.set_setting("browser.max_steps", max_steps)
    audit = Audit(st)
    hands = build_hands(st, audit, tmp_path / "v.json")
    hands.vault.b = MemoryBackend()
    hands.grants.allow("127.0.0.1", "read")
    if interact:
        hands.grants.allow("127.0.0.1", "interact")
    notifier = Notifier(audit)
    svc = SimpleNamespace(cfg=SimpleNamespace(home=tmp_path), st=st, audit=audit, bus=EventBus(), notifier=notifier,
                          hands=hands, llm=None)
    b = build_browser(svc, tmp_path / "br", run_async=False, ask_local=lambda k, p: asks(k, p))
    b.svc, b.hands, b.st, b.audit = svc, hands, st, audit
    return b


def skip_if_no_browser(b):
    try:
        b.manager.close(b.manager.open("")["id"])
        b.manager.close_all()
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"no usable browser: {e}")


def ref_in(prompt: str, role: str, name: str) -> str:
    """The ref of the newest `[eN] role "name..."` line in the prompt (the snapshot the model is looking at)."""
    for line in reversed(prompt.splitlines()):
        m = re.match(rf'\s*\[(e\d+)\] {role} "[^"]*{re.escape(name)}', line)  # `role` may be a regex
        if m:
            return m.group(1)
    raise AssertionError(f"no {role} {name!r} in the prompt")


class Script:
    """Scripted model: a list of steps; a step is a JSON string or a callable(prompt) -> JSON string. After the script ends it
    repeats `tail` (a callable) or finishes. Records every prompt."""

    def __init__(self, steps, tail=None):
        self.steps, self.tail, self.i, self.prompts = list(steps), tail, 0, []

    def __call__(self, kind, prompt):
        self.prompts.append(prompt)
        i, self.i = self.i, self.i + 1
        if i < len(self.steps):
            s = self.steps[i]
            return s(prompt) if callable(s) else s
        return self.tail(prompt, i) if self.tail else J(final="done")


def actions(history):
    return [h for h in history if h.startswith("ACTION")]


def approve_and_resume(b, rid, limit=20):
    """Play the human: approve every pending review and resume until the run leaves `awaiting_review`. Returns review count."""
    n = 0
    while b.runs.get(rid)["status"] == "awaiting_review" and n < limit:
        b.hands.executor.resolve(b.runs.get(rid)["review_id"], True)
        n += 1
        b.runs.resume(rid)
    return n


def type_args(sid, ref, text, **kw):
    return {"session_id": sid, "ref": ref, "text": text, **kw}


# ---- baseline behaviour that must not regress (BF-Q3) ------------------------------------------------------------------

def tool_risk(b, name, args):
    return b.hands.registry.get(name).effective(args).risk


def open_and_snap(b, site, path):
    sid = b.manager.open(site.base + path)["id"]
    return sid, b.manager.snapshot(sid)


def element(snap, role, name):
    return next(e["ref"] for e in snap["elements"] if e["role"] == role and name in (e["name"] or ""))


def test_purchase_click_stays_reviewed(tmp_path, site, cleanup):
    b = make_flow(tmp_path, site, interact=True, asks=lambda k, p: J(final="x"))
    cleanup.append(b)
    skip_if_no_browser(b)
    sid, snap = open_and_snap(b, site, "/shop/checkout")
    assert tool_risk(b, "browser_click", {"session_id": sid, "ref": element(snap, "button", "Buy now")}) >= Risk.WRITE_EXTERNAL


def test_post_search_form_stays_external(tmp_path, site, cleanup):
    b = make_flow(tmp_path, site, interact=True, asks=lambda k, p: J(final="x"))
    cleanup.append(b)
    skip_if_no_browser(b)
    sid, snap = open_and_snap(b, site, "/shop/post-search")
    ref = element(snap, "searchbox", "Search shop") if any(e["role"] == "searchbox" for e in snap["elements"]) \
        else next(e["ref"] for e in snap["elements"] if "Search shop" in (e["name"] or ""))
    assert tool_risk(b, "browser_type", type_args(sid, ref, "x", submit=True)) >= Risk.WRITE_EXTERNAL


def test_password_typing_stays_credential_level(tmp_path, site, cleanup):
    b = make_flow(tmp_path, site, interact=True, asks=lambda k, p: J(final="x"))
    cleanup.append(b)
    skip_if_no_browser(b)
    sid, snap = open_and_snap(b, site, "/login")
    ref = next(e["ref"] for e in snap["elements"] if e.get("type") == "password")
    assert tool_risk(b, "browser_type", type_args(sid, ref, "hunter2")) == Risk.CREDENTIAL


def test_first_interaction_on_a_new_site_is_reviewed_today(tmp_path, site, cleanup):
    """Current behaviour (documented, still true after the fix for plain 'Approve'): no grant = review."""
    b = make_flow(tmp_path, site, asks=lambda k, p: J(final="x"))
    cleanup.append(b)
    skip_if_no_browser(b)
    sid, snap = open_and_snap(b, site, "/shop")
    res = b.hands.executor.execute("browser_click", {"session_id": sid, "ref": element(snap, "link", "Today's Deals")},
                                   Ctx(actor="user", user_text="x", autonomy=b.hands.autonomy()))
    assert res.status == "review" and "first 'interact' use of 127.0.0.1" in res.reason


# ---- B-01: approving never remembers anything -------------------------------------------------------------------------

def test_approve_and_allow_site_records_an_interact_grant(tmp_path, site, cleanup):
    script = Script([J("browser_open", {"url": site.base + "/shop"}), J("browser_snapshot"),
                     lambda p: J("browser_click", {"ref": ref_in(p, "link", "Today's Deals")})])
    b = make_flow(tmp_path, site, asks=script)
    cleanup.append(b)
    skip_if_no_browser(b)
    run = b.runs.start("look at deals")
    rid = b.runs.get(run["id"])["review_id"]
    assert rid and not b.hands.grants.covers("127.0.0.1", "interact")
    # executor level on purpose: the HTTP test client runs the app on another event loop than the browser (60 s of timeouts);
    # PB-05 adds the `allow_domain` field to POST /api/reviews/{id}/decide and tests that pass-through
    b.hands.executor.resolve(rid, True, allow_domain=True)
    assert b.hands.grants.covers("127.0.0.1", "interact"), "approve-and-allow must record (domain, 'interact')"


def test_one_approval_per_site_per_run_is_enough(tmp_path, site, cleanup):
    script = Script([J("browser_open", {"url": site.base + "/shop"}), J("browser_snapshot"),
                     lambda p: J("browser_click", {"ref": ref_in(p, "link", "Today's Deals")}),
                     J("browser_snapshot"),
                     lambda p: J("browser_click", {"ref": ref_in(p, "link", "Deal of the day")}),
                     J(final="Opened the deal.")])
    b = make_flow(tmp_path, site, asks=script)
    cleanup.append(b)
    skip_if_no_browser(b)
    run = b.runs.start("open the first deal")
    reviews = approve_and_resume(b, run["id"])
    assert b.runs.get(run["id"])["status"] == "done"
    assert reviews == 1, f"{reviews} approvals for 2 clicks on the same site in one run"


# ---- B-02: approved action fails with 'element is gone' ---------------------------------------------------------------

def test_approved_action_survives_a_page_change_while_waiting(tmp_path, site, cleanup):
    b = make_flow(tmp_path, site, asks=lambda k, p: J(final="x"))
    cleanup.append(b)
    skip_if_no_browser(b)
    sid, snap = open_and_snap(b, site, "/shop")
    ctx = Ctx(actor="user", user_text="x", autonomy=b.hands.autonomy())
    args = {"session_id": sid, "ref": element(snap, "link", "Today's Deals")}
    pending = b.hands.executor.execute("browser_click", args, ctx)
    assert pending.status == "review"
    b.manager.open(site.base + "/shop?again=1", session_id=sid)  # the page changes while the review waits
    res = b.hands.executor.resolve(pending.review_id, True)
    assert res.status == "ok", f"{res.status} {res.error_code} {res.reason}"


def test_a_ref_removed_by_a_re_render_is_stale_before_any_review(tmp_path, site, cleanup):
    """PB-13: the 'element e9 is gone' toast used to appear AFTER a human approved. Now the dead ref is refused up front
    (STALE_REF, with the instruction to re-snapshot) and no review is created."""
    b = make_flow(tmp_path, site, interact=True, asks=lambda k, p: J(final="x"))
    cleanup.append(b)
    skip_if_no_browser(b)
    sid, snap = open_and_snap(b, site, "/shop")
    old = next(e["ref"] for e in snap["elements"] if "Search shop" in (e["name"] or ""))
    b.manager.type(sid, old, "mob")
    res = b.hands.executor.execute("browser_type", type_args(sid, old, "mobiles"), Ctx(actor="user", user_text="x"))
    assert res.status == "error" and res.error_code == "STALE_REF" and "browser_snapshot" in res.reason
    assert res.review_id is None


# ---- B-03: the search never gets submitted ----------------------------------------------------------------------------

def test_search_submit_in_a_get_search_box_is_not_an_external_write(tmp_path, site, cleanup):
    b = make_flow(tmp_path, site, interact=True, asks=lambda k, p: J(final="x"))
    cleanup.append(b)
    skip_if_no_browser(b)
    sid, snap = open_and_snap(b, site, "/shop")
    ref = next(e["ref"] for e in snap["elements"] if "Search shop" in (e["name"] or ""))
    assert tool_risk(b, "browser_type", type_args(sid, ref, "mobiles", submit=True)) <= Risk.WRITE_LOCAL


def test_search_task_finishes_without_review_when_the_site_is_allowed(tmp_path, site, cleanup):
    script = Script([J("browser_open", {"url": site.base + "/shop"}), J("browser_snapshot"),
                     lambda p: J("browser_type", {"ref": ref_in(p, r"(?:searchbox|textbox|combobox)", "Search shop"),
                                               "text": "mobiles", "submit": True}),
                     J("browser_read"), J(final="Found 12 results for mobiles.")])
    b = make_flow(tmp_path, site, interact=True, asks=script)
    cleanup.append(b)
    skip_if_no_browser(b)
    run = b.runs.start("search the shop for mobiles")
    got = b.runs.get(run["id"])
    assert got["status"] == "done", got["status"]
    for _ in range(40):  # the form submit navigates asynchronously; give the server a moment to see it
        if site.state["searches"]:
            break
        time.sleep(0.1)
    assert site.state["searches"] == ["mobiles"]


# ---- B-04 / B-06: unbounded effort, weak stall detection --------------------------------------------------------------

def test_total_actions_never_exceed_the_step_budget_across_resumes(tmp_path, site, cleanup):
    counter = {"n": 0}

    def wander(prompt, i):
        counter["n"] += 1
        return J("browser_scroll", {"dy": 100 + counter["n"]})
    script = Script([J("browser_open", {"url": site.base + "/shop"})], tail=wander)
    b = make_flow(tmp_path, site, interact=True, max_steps=4, asks=script)
    cleanup.append(b)
    skip_if_no_browser(b)
    run = b.runs.start("wander")
    got = b.runs.get(run["id"])
    assert len(actions(got["history"])) <= 4, f"{len(actions(got['history']))} actions with a budget of 4"


def test_alternating_actions_on_an_unchanged_page_are_a_stall(tmp_path, site, cleanup):
    def alternate(prompt, i):
        return J("browser_snapshot") if i % 2 == 0 else J("browser_find", {"text": "mobiles"})
    script = Script([J("browser_open", {"url": site.base + "/shop"})], tail=alternate)
    b = make_flow(tmp_path, site, interact=True, max_steps=12, asks=script)
    cleanup.append(b)
    skip_if_no_browser(b)
    run = b.runs.start("find mobiles")
    got = b.runs.get(run["id"])
    assert len(actions(got["history"])) <= 10, f"{len(actions(got['history']))} actions on an unchanged page"


# ---- B-07: step counter ------------------------------------------------------------------------------------------------

def test_steps_count_the_whole_run_across_resumes(tmp_path, site, cleanup):
    script = Script([J("browser_open", {"url": site.base + "/shop"}), J("browser_snapshot"),
                     lambda p: J("browser_click", {"ref": ref_in(p, "link", "Today's Deals")}),
                     J("browser_snapshot"), J(final="Looked at the deals.")])
    b = make_flow(tmp_path, site, asks=script)
    cleanup.append(b)
    skip_if_no_browser(b)
    run = b.runs.start("look at deals")
    approve_and_resume(b, run["id"])
    got = b.runs.get(run["id"])
    assert got["status"] == "done"
    assert got["steps"] == len(actions(got["history"])), f"steps={got['steps']} actions={len(actions(got['history']))}"


# ---- B-10: a cancelled run's pending review can still be approved and executed ---------------------------------------

def test_approving_a_review_of_a_cancelled_run_does_not_execute_it(tmp_path, site, cleanup):
    script = Script([J("browser_open", {"url": site.base + "/shop"}), J("browser_snapshot"),
                     lambda p: J("browser_click", {"ref": ref_in(p, "link", "Today's Deals")}), J(final="ok")])
    b = make_flow(tmp_path, site, asks=script)
    cleanup.append(b)
    skip_if_no_browser(b)
    run = b.runs.start("deals")
    rid = b.runs.get(run["id"])["review_id"]
    b.runs.cancel(run["id"])
    with pytest.raises(Conflict):  # the review was rejected when the run was cancelled
        b.hands.executor.resolve(rid, True)
    assert not any(path == "/shop/deals" for _, path in site.state["hits"]), "the click ran although its run was cancelled"

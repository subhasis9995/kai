"""PB-05 / BF-A1 + PB-09 (idempotent approval, decide hook): "Approve and allow this site" records an interact grant; plain
approval never does; nothing above WRITE_LOCAL is ever granted this way. Uses an in-process fake `interact` tool, so no browser."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel

from kai.audit import Audit
from kai.errors import Conflict, install_handlers
from kai.hands import build_hands
from kai.hands_api import make_hands_api
from kai.policy import Ctx
from kai.store import Store
from kai.tools_registry import Risk, Tool
from kai.vault import MemoryBackend


class Args(BaseModel):
    url: str = "https://shop.example.com/x"
    sku: str = ""


def host(a):
    return a["url"].split("/")[2]


@pytest.fixture
def env(tmp_path):
    st = Store(tmp_path / "d.db")
    audit = Audit(st)
    h = build_hands(st, audit, tmp_path / "v.json")
    h.vault.b = MemoryBackend()
    ran = []
    h.registry.register(Tool("site_click", "click", Args, Risk.WRITE_LOCAL, lambda url, sku="": ran.append(url) or "clicked",
                             tags=("interact",), domain_fn=host))
    h.registry.register(Tool("site_buy", "buy", Args, Risk.WRITE_LOCAL, lambda url, sku="": ran.append(url) or "bought",
                             tags=("interact",), domain_fn=host, risk_fn=lambda a: Risk.FINANCIAL))
    h.registry.register(Tool("site_login", "login", Args, Risk.WRITE_LOCAL, lambda url, sku="": ran.append(url) or "in",
                             tags=("login",), domain_fn=host))
    h.registry.register(Tool("site_read", "read", Args, Risk.READ, lambda url, sku="": "r", domain_fn=host))
    decided = []
    app = FastAPI()
    install_handlers(app)
    app.include_router(make_hands_api(h, st, audit, on_decided=lambda rid, approve: decided.append((rid, approve))))
    return TestClient(app), h, ran, decided, st


def propose(h, tool="site_click", url="https://shop.example.com/x"):
    res = h.executor.execute(tool, {"url": url}, Ctx(actor="user", user_text="x", autonomy=h.autonomy()))
    assert res.status == "review", res
    return res.review_id


def test_review_remembers_the_domain_it_was_proposed_for(env):
    c, h, *_ = env
    rid = propose(h)
    assert h.reviews.get(rid)["domain"] == "shop.example.com"


def test_plain_approval_never_creates_a_grant(env):
    c, h, ran, *_ = env
    h.executor.resolve(propose(h), True)
    assert not h.grants.covers("shop.example.com", "interact")
    propose(h)  # the next click on the same site is reviewed again (this is the documented, safe default)


def test_approve_and_allow_records_a_grant_and_stops_further_reviews(env):
    c, h, ran, *_ = env
    res = h.executor.resolve(propose(h), True, allow_domain=True)
    assert res.status == "ok" and res.granted_domain == "shop.example.com"
    assert h.grants.covers("shop.example.com", "interact")
    again = h.executor.execute("site_click", {"url": "https://shop.example.com/y"}, Ctx(actor="user", user_text="x", autonomy=h.autonomy()))
    assert again.status == "ok" and len(ran) == 2


def test_grant_is_scoped_to_that_domain_only(env):
    c, h, *_ = env
    h.executor.resolve(propose(h), True, allow_domain=True)
    other = h.executor.execute("site_click", {"url": "https://other.example.org/"}, Ctx(actor="user", user_text="x", autonomy=h.autonomy()))
    assert other.status == "review"


def test_grant_is_recorded_with_its_source_and_audited(env):
    c, h, ran, decided, st = env
    h.executor.resolve(propose(h), True, allow_domain=True)
    row = st.conn.execute("select source from grant_ where domain='shop.example.com' and kind='interact'").fetchone()
    assert row["source"] == "review"
    assert st.conn.execute("select count(*) n from audit where action='grant.allow' and target='shop.example.com'").fetchone()["n"] == 1


def test_allow_domain_is_ignored_above_write_local(env):
    c, h, *_ = env
    rid = propose(h, "site_buy")  # a FINANCIAL click: reviewed because of its risk, not because of a missing grant
    res = h.executor.resolve(rid, True, allow_domain=True)
    assert res.granted_domain is None and not h.grants.covers("shop.example.com", "interact")


def test_allow_domain_never_grants_login(env):
    c, h, *_ = env
    rid = propose(h, "site_login")
    res = h.executor.resolve(rid, True, allow_domain=True)
    assert res.granted_domain is None
    assert not h.grants.covers("shop.example.com", "login") and not h.grants.covers("shop.example.com", "interact")


def test_rejecting_with_allow_domain_grants_nothing(env):
    c, h, ran, *_ = env
    res = h.executor.resolve(propose(h), False, allow_domain=True)
    assert res.status == "denied" and not h.grants.covers("shop.example.com", "interact") and ran == []


def test_second_approval_is_refused_and_never_runs_the_action_twice(env):
    c, h, ran, *_ = env
    rid = propose(h)
    assert h.executor.resolve(rid, True).status == "ok"
    with pytest.raises(Conflict):  # existing contract (tests/test_executor.py): a second approval is an error, not a quiet ok
        h.executor.resolve(rid, True, allow_domain=True)
    assert len(ran) == 1


def test_approving_a_rejected_review_is_still_refused(env):
    c, h, *_ = env
    rid = propose(h)
    h.executor.resolve(rid, False)
    with pytest.raises(Conflict):
        h.executor.resolve(rid, True)


# ---- over HTTP ---------------------------------------------------------------------------------------------------------

def test_api_decide_accepts_allow_domain_and_reports_the_grant(env):
    c, h, ran, decided, _ = env
    rid = propose(h)
    out = c.post(f"/api/reviews/{rid}/decide", json={"approve": True, "allow_domain": True}).json()
    assert out["status"] == "ok" and out["granted_domain"] == "shop.example.com"
    assert h.grants.covers("shop.example.com", "interact")


def test_api_plain_decide_reports_no_grant(env):
    c, h, *_ = env
    out = c.post(f"/api/reviews/{propose(h)}/decide", json={"approve": True}).json()
    assert out["granted_domain"] is None


def test_api_offers_allow_domain_only_for_first_interaction_reviews(env):
    c, h, *_ = env
    first = propose(h)
    buy = propose(h, "site_buy")
    rows = {r["id"]: r for r in c.get("/api/reviews").json()["reviews"]}
    assert rows[first]["allow_domain_offer"] is True and rows[first]["domain"] == "shop.example.com"
    assert rows[buy]["allow_domain_offer"] is False
    assert c.get(f"/api/reviews/{first}").json()["allow_domain_offer"] is True


def test_api_decide_calls_the_decided_hook_for_approve_and_reject_but_not_for_a_refused_decision(env):
    c, h, ran, decided, _ = env
    a, b = propose(h), propose(h, url="https://shop.example.com/z")
    c.post(f"/api/reviews/{a}/decide", json={"approve": True})
    c.post(f"/api/reviews/{b}/decide", json={"approve": False})
    assert decided == [(a, True), (b, False)]
    c.post(f"/api/reviews/{b}/decide", json={"approve": True})  # rejected review: refused with 409
    assert decided == [(a, True), (b, False)]

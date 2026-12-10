from fastapi import FastAPI
from fastapi.testclient import TestClient

from kai.audit import Audit
from kai.errors import install_handlers
from kai.gateway_llm import GatewayLLM
from kai.obs_api import make_obs_api
from kai.store import Store
from kai.usage import Budgets, Ledger


class L:
    def __call__(self, k, p):
        return "ok"


def client(tmp_path):
    st = Store(tmp_path / "d.db")
    lg, au = Ledger(st), Audit(st)
    b = Budgets(st, lg)
    gw = GatewayLLM(L(), L(), au, lg, b, sleep=lambda s: None)
    app = FastAPI()
    install_handlers(app)
    app.include_router(make_obs_api(st, lg, au, b, gw))
    return TestClient(app), gw, b


def test_usage_and_meter(tmp_path):
    c, gw, b = client(tmp_path)
    gw.ask("chat", "hello")
    u = c.get("/api/usage").json()
    assert u["summary"]["today"]["calls"] == 1 and u["budget"]["level"] == "ok"
    assert u["by_day"][0]["local_tokens"] > 0 and u["by_feature"]
    assert c.get("/api/usage/meter").json()["level"] == "ok"


def test_budget_put_validates(tmp_path):
    c, gw, b = client(tmp_path)
    assert c.put("/api/usage/budget", json={"daily": 500, "monthly": 5000}).json()["daily_cap"] == 500
    r = c.put("/api/usage/budget", json={"daily": -1})
    assert r.status_code == 400 and r.json()["error"]["code"] == "VALIDATION"


def test_audit_read_only_and_filters(tmp_path):
    c, gw, b = client(tmp_path)
    gw.ask("chat", "x")
    rows = c.get("/api/audit?action=llm.call").json()["events"]
    assert rows and rows[0]["action"] == "llm.call"
    assert c.delete("/api/audit").status_code in (404, 405)


def test_health(tmp_path):
    c, gw, b = client(tmp_path)
    h = c.get("/api/health").json()
    assert h["status"] == "ok" and h["breakers"]["local"]["state"] == "closed" and "recent_errors" in h

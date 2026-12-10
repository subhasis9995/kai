"""P34-11: the real app assembly exposes the hands, and the ADK agent's tools now go through policy + audit."""
from fastapi.testclient import TestClient

from kai.__main__ import _build
from kai.config import Config
from kai.store import Store
from kai.webapp import build_web


class FakeReg:
    def __init__(self):
        self.v = {}

    def get(self, n):
        return self.v.get(n)

    def set(self, n, x):
        self.v[n] = x

    def delete(self, n):
        self.v.pop(n, None)


def assemble(tmp_path):
    cfg = Config(home=tmp_path)
    st = Store(tmp_path / "k.db")
    lib, ap, _ = _build(cfg, st)
    app, svc = build_web(cfg, st, lib, ap, registry=FakeReg())
    return TestClient(app), svc


def test_hands_endpoints_served_and_tools_registered(tmp_path):
    c, svc = assemble(tmp_path)
    for path in ("/api/reviews", "/api/receipts", "/api/permissions", "/api/agent/state", "/api/tools"):
        assert c.get(path).status_code == 200, path
    names = {t["name"] for t in c.get("/api/tools").json()["tools"]}
    assert len(names) > 0


def test_browser_endpoints_and_tools_registered_without_launching_a_browser(tmp_path):
    c, svc = assemble(tmp_path)
    assert svc.browser is not None and svc.browser.manager._runner is None  # lazy
    assert c.get("/api/browser/sessions").json()["sessions"] == []
    assert c.get("/api/browser/runs").json()["runs"] == []
    names = {t["name"] for t in c.get("/api/tools").json()["tools"]}
    assert {"browser_open", "browser_click", "browser_fill_secret", "request_user"} <= names
    assert svc.browser.manager._runner is None  # still nothing launched
    risks = {t["name"]: t["risk"] for t in c.get("/api/tools").json()["tools"]}
    assert risks["browser_open"] == "READ" and risks["browser_fill_secret"] == "CREDENTIAL"


def test_browse_command_starts_a_run(tmp_path):
    c, svc = assemble(tmp_path)
    started = []

    class FakeRuns:
        def find_resumable(self, goal, origin):    # PB-23: the same goal in the same chat offers the stopped run
            return None

        def start(self, goal, session_id=None, origin="", context=""):
            started.append(goal)
            return {"id": "run1"}
    # the chat engine built by build_web is reachable through the app state; drive it via the API
    sid = c.post("/api/chat/sessions", json={}).json()["id"]
    svc.browser.runs.start = FakeRuns().start  # replace the durable runner for this test
    svc.chat.llm = lambda kind, prompt: '{"has_typo": false}'   # the typo check needs a model; offline it asks first (PI-22)
    r = c.post(f"/api/chat/sessions/{sid}/messages", json={"text": "/browse find the top story", "client_id": "c1"})
    assert r.status_code == 200
    msgs = c.get(f"/api/chat/sessions/{sid}/messages").json()["messages"]
    last = [m for m in msgs if m["role"] == "assistant"][-1]
    assert "browsing for: find the top story" in last["content"] and last["meta"]["browser_run"] == "run1"
    assert started == ["find the top story"]


def test_full_assembly_serves_every_agent_api_and_registers_all_tool_families(tmp_path):
    c, svc = assemble(tmp_path)
    for path in ("/api/documents", "/api/finance/imports", "/api/pdfjobs", "/api/computer/status", "/api/google/status",
                 "/api/mail/status", "/api/browser/recipes", "/api/finance/budgets"):
        assert c.get(path).status_code == 200, path
    names = {t["name"] for t in c.get("/api/tools").json()["tools"]}
    for fam in ("browser_open", "computer_run", "mail_send", "cal_create", "doc_read_text", "pdf_fill", "fin_summary"):
        assert fam in names, fam
    risks = {t["name"]: t["risk"] for t in c.get("/api/tools").json()["tools"]}
    assert risks["mail_send"] == "WRITE_EXTERNAL" and risks["pdf_fill"] == "WRITE_LOCAL" and risks["fin_summary"] == "READ"
    assert svc.pdfjobs is not None and svc.finance is not None and svc.documents is not None

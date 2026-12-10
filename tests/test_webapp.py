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


def client(tmp_path):
    cfg = Config(home=tmp_path)
    st = Store(tmp_path / "k.db")
    lib, ap, _ = _build(cfg, st)
    app, svc = build_web(cfg, st, lib, ap, registry=FakeReg())
    return TestClient(app), svc


def test_every_page_and_api_is_served(tmp_path):
    c, svc = client(tmp_path)
    apis = ["/api/health", "/api/usage", "/api/audit", "/api/profile", "/api/cards", "/api/cards/days", "/api/jobs",
            "/api/memory", "/api/memory/style", "/api/search?q=x", "/api/voice/status", "/api/autostart", "/api/notify/mute",
            "/api/chat/sessions"]
    for a in apis:
        r = c.get(a)
        assert r.status_code == 200, (a, r.text[:200])


def test_chat_turn_wires_ladder_memory_and_usage_end_to_end(tmp_path):
    c, svc = client(tmp_path)

    class Fake:
        def ask(self, kind, prompt, **kw):
            from kai.gateway_llm import Reply
            out = {"assess": '{"answer": "Hi there", "confidence": 0.95, "needs_web": false, "needs_expert": false}',
                   "route": '{"intent": "chat"}', "memory_extract": '{"facts": []}'}.get(kind, "{}")
            return Reply(out, "local", "local", "m", 5, 5, 1)

        def __call__(self, kind, prompt):
            return self.ask(kind, prompt).text

    svc.ladder.llm = Fake()
    svc.ladder.evidence = lambda qs: (_ for _ in ()).throw(AssertionError('no network in tests'))
    svc.learner.m.llm = Fake()
    if svc.chat.cognition is not None:
        svc.chat.cognition.llm = Fake()  # the tool-calling brain must not reach a real Ollama on the dev machine
    svc.chat.llm = Fake()  # chat_step (E-CHAT2 tool-decision) has no script entry -> BadOutput -> falls to the ladder
    if getattr(svc, "onebrain", None) is not None:
        svc.onebrain.llm = Fake()  # the brain's understand step: an unusable verdict -> rules decide; without this it reached a real Ollama whenever one was running
    sid = c.post("/api/chat/sessions").json()["id"]
    r = c.post(f"/api/chat/sessions/{sid}/messages", json={"text": "hello how are you doing my friend", "client_id": "c1"})
    assert r.status_code == 200 and "Hi there" in r.text


def test_events_pump_publishes_jobs_meter_models_tasks_and_notifications(tmp_path):
    c, svc = client(tmp_path)
    q = svc.bus.subscribe()
    svc.st.create_task("web", "me", "write hello.py")
    svc.pump.tick()
    kinds = set()
    while not q.empty():
        kinds.add(q.get_nowait()["type"])
    assert {"jobs", "meter", "models", "tasks"} <= kinds
    svc.notifier.notify("Good morning", "hi", kind="greeting")
    e = q.get(timeout=1)
    assert e["type"] == "notification" and e["data"]["title"] == "Good morning"


def test_spa_route_is_mounted_and_not_wrapped_by_old_shell(tmp_path):
    c, svc = client(tmp_path)
    r = c.get("/app/chat")
    assert r.status_code in (200, 503) and "shell.js" not in r.text and "content-security-policy" in r.headers


def test_token_guard_enabled_by_env(tmp_path, monkeypatch):
    monkeypatch.setenv("KAI_TOKEN", "tok123")
    c, svc = client(tmp_path)
    assert c.get("/api/profile").status_code == 401
    assert c.get("/api/profile", headers={"X-Kai-Token": "tok123"}).status_code == 200
    assert c.get("/api/health").status_code == 200

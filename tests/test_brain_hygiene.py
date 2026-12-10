"""PD-15 / DB-M6: export, forget(query) preview-then-confirm with audit, health report."""
from fastapi import FastAPI
from fastapi.testclient import TestClient
from tests.test_brain import _age, mk

from kai.audit import Audit
from kai.errors import install_handlers
from kai.memory_api import make_memory_api


def client(tmp_path):
    ms, cx, b = mk(tmp_path)
    au = Audit(ms.st)
    app = FastAPI()
    install_handlers(app)
    app.include_router(make_memory_api(ms, None, au, ms.st, brain=b))
    return TestClient(app), ms, cx, b, au


def test_export_has_memories_and_cortex(tmp_path):
    c, ms, cx, b, _ = client(tmp_path)
    ms.add("User has a pet dog", "fact")
    cx.remember_semantic("user", "likes", "tea")
    d = c.get("/api/memory/export").json()
    assert len(d["memories"]) == 1 and len(d["cortex"]) == 1


def test_forget_previews_first_and_deletes_only_on_confirm(tmp_path):
    c, ms, cx, b, au = client(tmp_path)
    a = ms.add("User has a pet dog", "fact")
    ms.add("User drinks coffee", "habit")
    p = c.post("/api/memory/forget", json={"query": "pet puppy"}).json()
    assert p["preview"] and not p["deleted"] and len(ms.list()) == 2
    ids = [x["id"] for x in p["preview"] if x["source"] == "memory"]
    assert a in ids
    d = c.post("/api/memory/forget", json={"query": "pet puppy", "confirm": True, "ids": ids}).json()
    assert d["deleted"] == len(ids) and [m["text"] for m in ms.list()] == ["User drinks coffee"]
    rows = au.st.conn.execute("select * from audit where action='memory.forget'").fetchall()
    assert len(rows) == 1


def test_confirm_without_ids_is_rejected(tmp_path):
    c, ms, *_ = client(tmp_path)
    ms.add("User has a pet dog", "fact")
    assert c.post("/api/memory/forget", json={"query": "pet", "confirm": True}).status_code == 400
    assert len(ms.list()) == 1


def test_health_counts_stale_and_contradictions(tmp_path):
    c, ms, cx, b, _ = client(tmp_path)
    old = ms.add("User has a pet dog", "fact")
    ms.add("User drinks coffee", "habit")
    _age(ms, old, 400)
    cx.remember_semantic("user", "theme", "dark")
    cx.remember_semantic("user", "theme", "light")
    h = c.get("/api/brain/health").json()
    assert h["memories"] == 2 and h["stale"] == 1 and h["superseded"] == 1 and h["cortex_active"] == 1
    assert h["token_estimate"] > 0 and "degraded" in h


def test_history_endpoint(tmp_path):
    c, ms, cx, b, _ = client(tmp_path)
    cx.remember_semantic("user", "theme", "dark")
    cx.remember_semantic("user", "theme", "light")
    h = c.get("/api/brain/history?subject=user&predicate=theme").json()["history"]
    assert [x["object"] for x in h] == ["dark", "light"]


def test_rank_endpoint(tmp_path):
    from kai.executive import Executive
    ms, cx, b = mk(tmp_path)
    ms.st.create_task("web", "me", "pay the bill")
    app = FastAPI()
    install_handlers(app)
    app.include_router(make_memory_api(ms, None, Audit(ms.st), ms.st, brain=b, executive=Executive(ms.st)))
    r = TestClient(app).get("/api/brain/rank?limit=5").json()["items"]
    assert r and r[0]["kind"] == "task" and r[0]["reason"] and r[0]["score"] > 0


def test_worker_endpoint(tmp_path):
    from pydantic import BaseModel

    from kai.tools_registry import Risk, Tool, ToolRegistry

    class Q(BaseModel):
        q: str = ""
    reg = ToolRegistry()
    reg.register(Tool("browser_open", "o", Q, Risk.READ, lambda q="": "ok"))
    ms, cx, b = mk(tmp_path)
    app = FastAPI()
    install_handlers(app)
    app.include_router(make_memory_api(ms, None, Audit(ms.st), ms.st, brain=b, registry=reg))
    r = TestClient(app).get("/api/brain/worker", params={"task": "check the website for the price"}).json()
    assert r["worker"] == "browser" and r["why"]


def test_entities_endpoint(tmp_path):
    from kai.entities import EntityStore
    from kai.observe import Observer
    ms, cx, b = mk(tmp_path)
    es = EntityStore(ms.st)
    b.entities = es
    es.upsert("Meesho", "org", ["messo"])
    Observer(ms.st, cx, es, ask=None)   # creates episode_entity
    cx.remember_semantic("Anita", "works_at", "Meesho")
    app = FastAPI()
    install_handlers(app)
    app.include_router(make_memory_api(ms, None, Audit(ms.st), ms.st, brain=b))
    d = TestClient(app).get("/api/brain/entities").json()
    assert d["entities"][0]["name"] == "Meesho" and d["entities"][0]["aliases"] == 2
    assert d["edges"] == [{"subject": "Anita", "predicate": "works_at", "object": "Meesho"}]


def test_preferences_endpoints(tmp_path):
    from kai.cards import CardStore
    from kai.feedback import FeedbackStore
    from kai.preferences import PreferenceModel
    from kai.profile import ProfileStore
    ms, cx, b = mk(tmp_path)
    prof, cards, fb = ProfileStore(ms.st), CardStore(ms.st), FeedbackStore(ms.st)
    prof.update({"topics": ["local"]})
    for i in range(3):
        cid = cards.upsert(uid=f"u{i}", day="2026-10-07", kind="news", category="tech", title=f"t{i}", body="b")
        fb.add("card", str(cid), "up")
    pm = PreferenceModel(ms.st, prof, cards, fb)
    pm.propose()
    app = FastAPI()
    install_handlers(app)
    app.include_router(make_memory_api(ms, None, Audit(ms.st), ms.st, brain=b, prefs=pm))
    c = TestClient(app)
    sug = c.get("/api/brain/preferences").json()["suggestions"]
    assert len(sug) == 1 and prof.get().topics == ["local"]
    assert c.post(f"/api/brain/preferences/{sug[0]['id']}/accept").json()["status"] == "accepted"
    assert prof.get().topics == ["local", "tech"] and c.get("/api/brain/preferences").json()["suggestions"] == []

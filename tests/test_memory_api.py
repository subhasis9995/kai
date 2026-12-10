from fastapi import FastAPI
from fastapi.testclient import TestClient

from kai.audit import Audit
from kai.errors import install_handlers
from kai.gateway_llm import Reply
from kai.memory import MemoryStore
from kai.memory_api import make_memory_api
from kai.store import Store
from kai.style import StyleProfile


class LLM:
    def ask(self, kind, prompt, **kw):
        return Reply("You like short answers.", "local", "local", "m", 1, 1, 1)


def mk(tmp_path):
    st = Store(tmp_path / "d.db")
    mem, au = MemoryStore(st), Audit(st)
    style = StyleProfile(st, LLM(), au, mem)
    app = FastAPI()
    install_handlers(app)
    app.include_router(make_memory_api(mem, style, au, st))
    return TestClient(app), mem, style, au


def test_add_list_edit_pin_delete(tmp_path):
    c, mem, style, au = mk(tmp_path)
    r = c.post("/api/memory", json={"text": "User likes chai", "kind": "preference"})
    mid = r.json()["id"]
    assert c.get("/api/memory").json()["memories"][0]["text"] == "User likes chai"
    assert c.put(f"/api/memory/{mid}", json={"text": "User likes masala chai"}).json()["text"] == "User likes masala chai"
    assert c.post(f"/api/memory/{mid}/pin", json={"value": True}).json()["pinned"] == 1
    assert c.get("/api/memory?q=masala").json()["memories"][0]["id"] == mid
    assert c.delete(f"/api/memory/{mid}").status_code == 200
    assert c.get("/api/memory").json()["memories"] == []
    acts = {a["action"] for a in au.query()}
    assert {"memory.add", "memory.edit", "memory.delete"} <= acts
    assert "chai" not in str(au.query())  # audit never stores the text


def test_hard_delete_requires_confirmation(tmp_path):
    c, mem, style, au = mk(tmp_path)
    mid = c.post("/api/memory", json={"text": "User has a secret hobby", "kind": "fact"}).json()["id"]
    r = c.delete(f"/api/memory/{mid}?hard=true")
    assert r.status_code == 400 and r.json()["error"]["code"] == "VALIDATION"
    assert len(mem.list(include_deleted=True)) == 1
    assert c.delete(f"/api/memory/{mid}?hard=true&confirm=true").status_code == 200
    assert mem.list(include_deleted=True) == []


def test_validation_and_notfound(tmp_path):
    c, *_ = mk(tmp_path)
    assert c.post("/api/memory", json={"text": "", "kind": "fact"}).status_code == 400
    assert c.post("/api/memory", json={"text": "x", "kind": "weird"}).status_code == 400
    assert c.put("/api/memory/99", json={"text": "x"}).status_code == 404


def test_share_toggle_and_style_endpoints(tmp_path):
    c, mem, style, au = mk(tmp_path)
    assert c.get("/api/memory").json()["share_claude"] is False
    assert c.put("/api/memory/share", json={"value": True}).json()["share_claude"] is True
    assert au.query(action="memory.share")
    assert c.put("/api/memory/style", json={"text": "You like brief answers."}).json()["locked"] is True
    s = c.get("/api/memory/style").json()
    assert s["text"] == "You like brief answers." and s["locked"] is True
    assert c.put("/api/memory/style/lock", json={"value": False}).json()["locked"] is False
    assert c.put("/api/memory/style", json={"text": "x" * 2000}).status_code == 400

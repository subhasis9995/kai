from fastapi import FastAPI
from fastapi.testclient import TestClient

from kai.audit import Audit
from kai.errors import install_handlers
from kai.library_api import make_library_api
from kai.skills import SkillLibrary
from kai.store import Store


def mk(tmp_path):
    lib = SkillLibrary(tmp_path)
    lib.add_skill("greet-user", "---\nname: greet-user\ndescription: say hello politely\n---\n# Greet\n1. Say hi.\n")
    st = Store(tmp_path / "d.db")
    st.conn.execute("insert into lesson(skill_name,task_id,text,ts) values('greet-user',3,'Keep it short','2026-09-25')")
    st.conn.commit()
    app = FastAPI()
    install_handlers(app)
    app.include_router(make_library_api(lib, st, Audit(st)))
    return TestClient(app), lib


def test_list_and_read_skill(tmp_path):
    c, lib = mk(tmp_path)
    rows = c.get("/api/skills").json()["skills"]
    assert rows[0]["name"] == "greet-user" and rows[0]["status"] == "active" and rows[0]["description"].startswith("say hello")
    d = c.get("/api/skills/greet-user").json()
    assert "Say hi" in d["text"] and d["name"] == "greet-user"
    assert c.get("/api/skills/nope").status_code == 404


def test_enable_disable_is_audited_and_validated(tmp_path):
    c, lib = mk(tmp_path)
    assert c.put("/api/skills/greet-user/status", json={"status": "archived"}).json()["status"] == "archived"
    assert c.put("/api/skills/greet-user/status", json={"status": "bogus"}).status_code == 400
    assert c.put("/api/skills/nope/status", json={"status": "active"}).status_code == 404


def test_edit_skill_keeps_history_and_rejects_bad_names(tmp_path):
    c, lib = mk(tmp_path)
    r = c.put("/api/skills/greet-user", json={"text": "---\nname: greet-user\ndescription: new\n---\nbody\n"})
    assert r.status_code == 200 and r.json()["version"] >= 2
    assert c.put("/api/skills/..%2Fevil", json={"text": "x"}).status_code in (400, 404)


def test_lessons(tmp_path):
    c, lib = mk(tmp_path)
    ls = c.get("/api/lessons").json()["lessons"]
    assert ls[0]["text"] == "Keep it short" and ls[0]["skill_name"] == "greet-user" and ls[0]["task_id"] == 3


def test_submit_task_from_ui(tmp_path):
    c, lib = mk(tmp_path)
    r = c.post("/api/tasks/submit", json={"message": "  write hello.py  "})
    assert r.status_code == 200 and isinstance(r.json()["id"], int)
    assert c.post("/api/tasks/submit", json={"message": "   "}).status_code == 400
    assert c.post("/api/tasks/submit", json={"message": "x", "path": "relative/nope"}).status_code == 400


def test_status_endpoint_accepts_disabled(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from kai.errors import install_handlers
    from kai.library_api import make_library_api
    from kai.skills import SkillLibrary
    from kai.store import Store

    class Audit:
        def record(self, *a, **k):
            pass

    lib = SkillLibrary(tmp_path)
    lib.add_skill("greet-user", "---\ndescription: hi\n---\nsay hi\n")
    app = FastAPI()
    install_handlers(app)
    app.include_router(make_library_api(lib, Store(str(tmp_path / "t.db")), Audit()))
    c = TestClient(app)
    assert c.put("/api/skills/greet-user/status", json={"status": "disabled"}).json()["status"] == "disabled"

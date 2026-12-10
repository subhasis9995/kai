"""PNT-07 / NT-4: FastAPI endpoints for notes, promotion, actions, and sync."""

from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kai.automation.todo import Todo
from kai.notes.api import make_notes_api
from kai.notes.store import NotesStore
from kai.store import Store


@pytest.fixture
def client(tmp_path):
    st = Store(tmp_path / "n_api.db")
    ns = NotesStore(st)
    todo = Todo(st)
    blog_svc = MagicMock()
    blog_svc.start = AsyncMock(return_value="blog_999")
    study_svc = MagicMock()
    study_svc.start = AsyncMock(return_value={"id": "study_888"})

    router = make_notes_api(ns, todo=todo, blog_service=blog_svc, study_service=study_svc)
    app = FastAPI()
    app.include_router(router)
    return TestClient(app), ns, todo


def test_notes_crud_api(client):
    c, ns, todo = client
    # 1. Create
    res = c.post("/api/notes", json={"title": "Kafka KIP-429", "body": "Cooperative sticky assignor", "urls": ["https://kafka.apache.org"], "tags": ["kafka"]})
    assert res.status_code == 200
    data = res.json()
    assert data["title"] == "Kafka KIP-429"
    nid = data["id"]

    # 2. Get
    res_get = c.get(f"/api/notes/{nid}")
    assert res_get.status_code == 200
    assert res_get.json()["id"] == nid

    # 3. List
    res_list = c.get("/api/notes?tag=kafka")
    assert res_list.status_code == 200
    assert len(res_list.json()["notes"]) == 1

    # 4. Update
    res_patch = c.patch(f"/api/notes/{nid}", json={"pinned": 1})
    assert res_patch.status_code == 200
    assert res_patch.json()["pinned"] == 1

    # 5. Promote
    res_promote = c.post(f"/api/notes/{nid}/promote", json={"due": "2026-10-20"})
    assert res_promote.status_code == 200
    assert "Promoted note" in res_promote.json()["message"]
    assert len(todo.list()) == 1

    # 6. Action: Blog
    res_act = c.post(f"/api/notes/{nid}/action", json={"action": "blog"})
    assert res_act.status_code == 200
    assert "blog_999" in res_act.json()["message"]

    # 7. Delete
    res_del = c.delete(f"/api/notes/{nid}")
    assert res_del.status_code == 200
    assert c.get(f"/api/notes/{nid}").status_code == 404


def test_notes_show_the_live_state_of_their_linked_job(tmp_path):
    st = Store(tmp_path / "n_job.db")
    ns = NotesStore(st)
    nid = ns.add_note(title="Kafka")
    ns.set_job_link(nid, "blog_1", "blog")
    plain = ns.add_note(title="No job")

    class Work:
        def find_job(self, jid):
            return {"status": "running", "step": "Writing the draft", "link": "/blog/blog_1", "source": "blog", "id": jid} if jid == "blog_1" else None

    app = FastAPI()
    app.include_router(make_notes_api(ns, work=Work()))
    c = TestClient(app)
    by_id = {n["id"]: n for n in c.get("/api/notes").json()["notes"]}
    assert by_id[nid]["job"] == {"status": "running", "step": "Writing the draft", "link": "/blog/blog_1", "source": "blog", "id": "blog_1"}
    assert by_id[plain].get("job") is None
    assert c.get(f"/api/notes/{nid}").json()["job"]["status"] == "running"

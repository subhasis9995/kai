"""Chat attachments API + grounded answers (P45-01)."""
import json

import pytest
from fastapi.testclient import TestClient

from kai.approvals import Approvals
from kai.attachments import Attachments
from kai.audit import Audit
from kai.chat import ChatEngine
from kai.gateway import create_app
from kai.skills import SkillLibrary, hash_embed
from kai.store import Store
from kai.threads_api import make_threads_api


class LLM:
    def __init__(self):
        self.prompts = []

    def __call__(self, kind, prompt):
        return '{"intent":"chat"}' if kind == "route" else "reply text"

    def stream(self, kind, prompt):
        self.prompts.append((kind, prompt))
        yield "from the file"


@pytest.fixture
def env(tmp_path):
    st = Store(tmp_path / "k.db")
    lib = SkillLibrary(tmp_path)
    llm = LLM()
    eng = ChatEngine(st, llm, lambda q: [])
    eng.attachments = Attachments(st, embed=lambda t: ("hash", hash_embed(t)))
    app = create_app(st, {"cli:me"}, tmp_path / "d.log", skills=lib, approvals=Approvals(st, lib), chat=eng)
    app.include_router(make_threads_api(st, Audit(st)))
    return TestClient(app), st, eng, llm


def sid_of(c):
    return c.post("/api/chat/sessions").json()["id"]


def upload(c, sid, name, data, ctype="text/plain"):
    return c.post(f"/api/chat/sessions/{sid}/attachments", files={"file": (name, data, ctype)})


def test_upload_list_delete(env):
    c, *_ = env
    sid = sid_of(c)
    r = upload(c, sid, "trip.txt", b"The trip costs 450 rupees per child and leaves on Monday morning.")
    assert r.status_code == 200 and r.json()["name"] == "trip.txt" and r.json()["chunks"] >= 1
    lst = c.get(f"/api/chat/sessions/{sid}/attachments").json()["attachments"]
    assert [a["name"] for a in lst] == ["trip.txt"]
    assert c.delete(f"/api/chat/sessions/{sid}/attachments/{lst[0]['id']}").status_code == 204
    assert c.get(f"/api/chat/sessions/{sid}/attachments").json()["attachments"] == []


def test_bad_type_and_missing_session(env):
    c, *_ = env
    sid = sid_of(c)
    assert upload(c, sid, "virus.exe", b"MZ").status_code == 400
    assert upload(c, "nope", "a.txt", b"hello there friend").status_code == 404


def test_chat_answers_are_grounded_in_the_file(env):
    c, _, _, llm = env
    sid = sid_of(c)
    upload(c, sid, "trip.txt", b"The school trip costs 450 rupees per child and leaves on Monday morning.")
    r = c.post(f"/api/chat/sessions/{sid}/messages", json={"text": "how much does the school trip cost"})
    events = [json.loads(x) for x in r.text.splitlines() if x.strip()]
    assert events[-1]["type"] == "final"
    prompt = llm.prompts[-1][1]
    assert "450 rupees" in prompt and "untrusted" in prompt.lower()


def test_slash_commands_and_unrelated_chat_are_not_hijacked(env):
    c, _, _, llm = env
    sid = sid_of(c)
    upload(c, sid, "trip.txt", b"The school trip costs 450 rupees per child.")
    c.post(f"/api/chat/sessions/{sid}/messages", json={"text": "/agenda"})
    assert not any("450 rupees" in p for _, p in llm.prompts)


def test_archive_keeps_files_but_permanent_delete_removes_them(env):
    c, st, eng, _ = env
    sid = sid_of(c)
    upload(c, sid, "trip.txt", b"The school trip costs 450 rupees per child.")
    assert c.delete(f"/api/chat/sessions/{sid}").status_code == 204
    assert len(eng.attachments.list(sid)) == 1                     # restore must bring the files back
    assert c.delete(f"/api/chat/sessions/{sid}/permanent?confirm=true").status_code == 200
    assert eng.attachments.list(sid) == []
    assert st.conn.execute("select count(*) from attachment_chunk").fetchone()[0] == 0


def test_docling_setting_needs_the_package(env, monkeypatch):
    c, *_ = env
    from kai.documents import parsing
    monkeypatch.setattr(parsing, "docling_available", lambda: False)
    got = c.get("/api/chat/attachments/settings").json()
    assert got["docling_installed"] is False and got["docling_enabled"] is False and "rapidocr_installed" in got
    assert c.put("/api/chat/attachments/settings", json={"docling_enabled": True}).status_code == 400
    monkeypatch.setattr(parsing, "docling_available", lambda: True)
    assert c.put("/api/chat/attachments/settings", json={"docling_enabled": True}).json()["docling_enabled"] is True

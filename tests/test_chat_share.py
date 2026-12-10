"""PR-02: send any finished item (research report, study course, blog post, note) into a chat as grounded context."""
import datetime as dt

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kai.attachments import Attachments
from kai.chat_share import ShareSource, make_share_api, share_to_chat
from kai.errors import NotFound, Validation
from kai.skills import hash_embed
from kai.store import Store

REPORT = ("# EV batteries in India\n\n## Market\nThe Indian EV battery market was worth 2.1 billion USD in 2025 [1]. "
          "Tata AutoComp and Exide lead local cell assembly [2].\n\n## Sources\n[1] IBEF\n[2] ET Auto\n")


def embed(text):
    return "hash", hash_embed(text)


@pytest.fixture
def st(tmp_path):
    return Store(tmp_path / "k.db")


@pytest.fixture
def att(st):
    return Attachments(st, embed=embed, clock=lambda: dt.datetime(2026, 11, 30, 9, 0))


def research_src(rid):
    if rid != "r1":
        raise NotFound("report not found")
    return {"title": "EV batteries in India", "summary": "A market review with 2 sources.", "markdown": REPORT}


def test_add_text_is_searchable_and_dedups(att, st):
    sid = st.create_session("x")
    a = att.add_text(sid, "Research - EV batteries.md", REPORT)
    assert a["duplicate"] is False and a["chunks"] >= 1
    assert att.add_text(sid, "Research - EV batteries.md", REPORT)["duplicate"] is True
    hits = att.search(sid, "who leads cell assembly", k=2)
    assert hits and "Exide" in hits[0]["text"]
    assert "untrusted" in att.context(sid, "battery market size")


def test_add_text_refuses_empty(att, st):
    with pytest.raises(Validation):
        att.add_text(st.create_session("x"), "empty.md", "   ")


def test_share_creates_a_chat_with_seed_message_and_context(att, st):
    out = share_to_chat(st, att, ShareSource("research", research_src), "r1")
    sid = out["session_id"]
    assert st.get_session(sid)["title"].startswith("EV batteries")
    msgs = st.get_chat(sid)
    seed = msgs[0]
    assert seed["role"] == "assistant" and "EV batteries in India" in seed["content"]
    assert (seed.get("meta") or {}).get("shared", {}).get("kind") == "research"
    assert att.list(sid)[0]["name"].startswith("Research - ")
    assert "Exide" in att.context(sid, "who leads cell assembly")


def test_share_into_an_existing_chat_keeps_it(att, st):
    sid = st.create_session("planning")
    out = share_to_chat(st, att, ShareSource("research", research_src), "r1", session=sid)
    assert out["session_id"] == sid and len(att.list(sid)) == 1


def test_share_unknown_item_is_not_found(att, st):
    with pytest.raises(NotFound):
        share_to_chat(st, att, ShareSource("research", research_src), "nope")


def test_share_item_without_text_is_refused(att, st):
    src = ShareSource("blog", lambda ref: {"title": "Draft", "summary": "", "markdown": ""})
    with pytest.raises(Validation):
        share_to_chat(st, att, src, "b1")


def test_api_routes_by_kind(att, st):
    app = FastAPI()
    from kai.errors import install_handlers
    install_handlers(app)
    app.include_router(make_share_api(st, att, [ShareSource("research", research_src)]))
    c = TestClient(app)
    r = c.post("/api/chat/share", json={"kind": "research", "ref": "r1"})
    assert r.status_code == 200 and r.json()["session_id"]
    assert c.post("/api/chat/share", json={"kind": "study", "ref": "c1"}).status_code == 400
    assert c.post("/api/chat/share", json={"kind": "research", "ref": "zz"}).status_code == 404
    assert c.get("/api/chat/share/kinds").json() == {"kinds": ["research"]}

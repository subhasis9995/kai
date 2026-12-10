"""PNT-14, PNT-15 / NT-5: the Notes hub API - lifecycle filters and counts, Start, done / reopen / archive, Google sync flag, goal link."""
from __future__ import annotations

import datetime
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kai.automation.goals import Goals
from kai.errors import install_handlers
from kai.notes.api import make_notes_api
from kai.notes.store import NotesStore
from kai.store import Store

TODAY = datetime.date.today().isoformat()


@pytest.fixture
def hub(tmp_path):
    st = Store(tmp_path / "h.db")
    ns, goals = NotesStore(st), Goals(st)
    blog, study = MagicMock(), MagicMock()
    blog.start = AsyncMock(return_value="blog_1")
    study.start = AsyncMock(return_value={"id": "study_1"})
    made, turns, said = [], [], []

    async def make_session(title):
        made.append(title)
        return "chat_new"

    chat = MagicMock()
    import asyncio

    def start(sid, text, client_id=None):
        asyncio.get_running_loop()              # like the real TurnRunner: only valid on the event loop thread
        turns.append((sid, text))

    chat.turns.start = start

    async def final(sid, kind, text, meta=None):
        said.append((sid, text, meta))
    chat._final = final
    app = FastAPI()
    install_handlers(app)
    app.include_router(make_notes_api(ns, blog_service=blog, study_service=study, make_session=make_session, chat=chat, goals=goals))
    return TestClient(app), ns, goals, dict(made=made, turns=turns, said=said, blog=blog)


def test_lifecycle_filters_counts_and_due_today(hub):
    c, ns, _, _ = hub
    a = ns.add_note(title="write a blog on Go", do_on=TODAY)
    b = ns.add_note(title="look at Infosys stock")
    d = ns.add_note(title="finished one")
    ns.set_status(d, "done")
    ids = lambda **q: {n["id"] for n in c.get("/api/notes", params=q).json()["notes"]}      # noqa: E731
    assert ids(status="open") == {a, b} and ids(status="done") == {d} and ids(kind="stock") == {b} and ids(due="today") == {a} and ids() == {a, b, d}
    assert c.get("/api/notes/counts").json() == {"open": 2, "in_progress": 0, "done": 1, "archived": 0, "due": 1}


def test_a_note_says_whether_it_synced_to_google_and_which_goal_holds_it(hub):
    c, ns, goals, _ = hub
    n = ns.add_note(title="write a blog on Go")
    assert c.get(f"/api/notes/{n}").json()["sync"] == "local"
    ns.set_google_link(n, "g123")
    assert c.get(f"/api/notes/{n}").json()["sync"] == "synced"
    g = goals.create("Launch the AI blog series")
    r = c.post(f"/api/notes/{n}/goal", json={"goal_id": g["id"]})
    assert r.status_code == 200 and r.json()["goal"] == {"id": g["id"], "title": "Launch the AI blog series"}
    assert {"kind": "note", "ref": n} in goals.get(g["id"])["links"]
    assert c.post(f"/api/notes/{n}/goal", json={"goal_id": None}).json().get("goal") is None
    assert goals.get(g["id"])["links"] == []
    assert c.post(f"/api/notes/{n}/goal", json={"goal_id": 9999}).status_code == 404


def test_start_a_blog_note_in_its_own_chat(hub):
    c, ns, _, fx = hub
    n = ns.add_note(title="write a blog on Go", session="chat_old", urls=["https://go.dev/blog"])
    r = c.post(f"/api/notes/{n}/start")
    assert r.status_code == 200 and r.json()["session"] == "chat_old" and r.json()["started"] is True
    assert r.json()["note"]["status"] == "in_progress" and not fx["made"]
    assert fx["blog"].start.call_args.kwargs["session"] == "chat_old"
    [(sid, text, meta)] = fx["said"]
    assert sid == "chat_old" and meta["work"]["source"] == "blog"


def test_start_a_stock_note_made_on_the_page_opens_a_new_chat_and_runs_a_turn(hub):
    c, ns, _, fx = hub
    n = ns.add_note(title="look at Infosys stock before results", source="api")
    r = c.post(f"/api/notes/{n}/start").json()
    assert r["session"] == "chat_new" and fx["made"]
    [(sid, text)] = fx["turns"]
    assert sid == "chat_new" and "Infosys" in text
    assert c.get(f"/api/notes/{n}").json()["session"] == "chat_new"


def test_done_reopen_archive_and_do_on(hub):
    c, ns, _, _ = hub
    n = ns.add_note(title="x")
    assert c.post(f"/api/notes/{n}/status", json={"status": "done"}).json()["done_at"]
    assert c.post(f"/api/notes/{n}/status", json={"status": "open"}).json()["done_at"] == ""
    assert c.post(f"/api/notes/{n}/status", json={"status": "archived"}).status_code == 200
    assert c.post(f"/api/notes/{n}/status", json={"status": "bogus"}).status_code in (400, 422)
    assert c.patch(f"/api/notes/{n}", json={"do_on": "2026-12-01"}).json()["do_on"] == "2026-12-01"
    assert c.patch(f"/api/notes/{n}", json={"do_on": "next tuesday"}).status_code in (400, 422)     # only a real date


def test_creating_a_note_on_the_page_classifies_it_and_reads_a_date(hub):
    c, _, _, _ = hub
    r = c.post("/api/notes", json={"title": "Build an app that tracks gym sets", "do_on": "2026-12-05"}).json()
    assert r["kind"] == "app" and r["status"] == "open" and r["do_on"] == "2026-12-05" and r["source"] == "api"

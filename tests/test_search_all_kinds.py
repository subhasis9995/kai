"""Global search also covers goals, notes, research reports, study courses, blog posts and documents. Each hit carries kind, id,
title, snippet and the `open` route; a missing feature (no table) just has no hits."""
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kai.automation.goals import Goals
from kai.blog.store import SCHEMA as BLOG
from kai.cards import CardStore
from kai.documents.store import SCHEMA as DOCS
from kai.errors import install_handlers
from kai.memory import MemoryStore
from kai.notes.store import NotesStore
from kai.research.store import SCHEMA as RESEARCH
from kai.search_all import make_search_api, search_all
from kai.store import Store
from kai.study.store import SCHEMA as STUDY

NOW = "2026-11-01T00:00:00+00:00"


def setup(tmp_path):
    st = Store(tmp_path / "d.db")
    cards, mem = CardStore(st), MemoryStore(st)
    Goals(st).create("Master kubernetes", outcome="Run my own cluster")
    notes = NotesStore(st)
    notes.add_note("Kubernetes ingress notes", "nginx vs traefik")
    gone = notes.add_note("old kubernetes note")
    notes.set_status(gone, "archived")
    for schema in (RESEARCH, STUDY, BLOG, DOCS):
        st.conn.executescript(schema)
    with st.conn:
        st.conn.execute("insert into research_report(id, topic, title, markdown, created_at, updated_at) values(?,?,?,?,?,?)",
                        ("r1", "container orchestration", "Kubernetes in 2026", "# Report\nKubernetes keeps winning.", NOW, NOW))
        st.conn.execute("insert into study_course(id, topic, subject, mode, level, summary, created, updated) values(?,?,?,?,?,?,?,?)",
                        ("c1", "Kubernetes basics", "devops", "course", "beginner", "Pods, services, deployments", NOW, NOW))
        st.conn.execute("insert into blog_post(id, slug, title, topic, final_markdown, created_at, updated_at) values(?,?,?,?,?,?,?)",
                        ("b1", "k8s", "Why I moved to Kubernetes", "k8s migration", "We moved to kubernetes last year.", NOW, NOW))
        st.conn.execute("insert into document(id, name, mime, sha256, size, path, text, created) values(?,?,?,?,?,?,?,?)",
                        ("d1", "cluster-runbook.pdf", "application/pdf", "x", 1, "p", "Restart the kubernetes control plane", NOW))
    return st, cards, mem


def test_every_kind_is_found_with_an_open_route(tmp_path):
    st, cards, mem = setup(tmp_path)
    r = search_all(st, cards, mem, "kubernetes")
    by = {h["kind"]: h for h in r["results"]}
    assert set(by) == {"goal", "note", "research", "study", "blog", "document"}
    assert by["goal"]["open"] == "/goals" and by["goal"]["title"] == "Master kubernetes"
    assert by["note"]["open"] == "/notes" and len(r["notes"]) == 1          # the archived note stays hidden
    assert by["research"]["open"] == "/research/r1" and by["research"]["title"] == "Kubernetes in 2026"
    assert by["study"]["open"] == "/study/c1" and by["blog"]["open"] == "/blog/b1" and by["document"]["open"] == "/documents"
    assert "kubernetes" in by["document"]["snippet"].lower()
    assert all({"kind", "id", "title", "snippet", "open"} <= set(h) for h in r["results"])
    assert r["total"] == len(r["results"]) + len(r["cards"]) + len(r["memories"]) + len(r["chats"]) + len(r["tasks"])


def test_missing_features_have_no_hits_and_do_not_break(tmp_path):
    st = Store(tmp_path / "bare.db")
    r = search_all(st, CardStore(st), MemoryStore(st), "anything")
    assert r["results"] == [] and r["goals"] == [] and r["total"] == 0


def test_limit_applies_per_kind_and_the_api_returns_results(tmp_path):
    st, cards, mem = setup(tmp_path)
    notes = NotesStore(st)
    for i in range(5):
        notes.add_note(f"kubernetes tip {i}")
    assert len(search_all(st, cards, mem, "kubernetes", limit=2)["notes"]) == 2
    app = FastAPI()
    install_handlers(app)
    app.include_router(make_search_api(st, cards, mem))
    body = TestClient(app).get("/api/search?q=runbook").json()
    assert [h["kind"] for h in body["results"]] == ["document"] and body["total"] == 1

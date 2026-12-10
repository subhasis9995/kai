from types import SimpleNamespace

from fastapi import FastAPI
from starlette.testclient import TestClient

from kai.activity_api import make_activity_api
from kai.audit import Audit
from kai.hands import build_hands
from kai.store import Store
from kai.threads.store import ThreadStore
from kai.vault import MemoryBackend


def test_needs_you_merges_reviews_and_thread_asks_and_matches_activity(tmp_path):
    st = Store(tmp_path / "test.db")
    audit = Audit(st)
    hands = build_hands(st, audit, tmp_path / "v.json")
    hands.vault.b = MemoryBackend()
    threads = ThreadStore(st, audit)

    # 1. Create a pending review with a mailbox account
    rv = hands.reviews.create(
        "mail_send",
        "WRITE_EXTERNAL",
        {"to": ["boss@work.com"], "subject": "Q4"},
        summary="Send Q4 report to boss@work.com",
        account="google:work@gmail.com",
    )

    # 2. Create a pursued thread with an open ask
    th = threads.create("Plan offsite")
    tref = th["ref"]
    threads.transition(tref, "pursue")
    ask = threads.mandate.ask(tref, "Which city?", options=["Austin", "Denver"])

    mail_stub = SimpleNamespace(
        list_accounts=lambda: [{"id": "google:work@gmail.com", "label": "Work", "color": "#2563EB", "email": "work@gmail.com"}],
    )
    svc = SimpleNamespace(
        st=st,
        audit=audit,
        hands=hands,
        threads=threads,
        google=SimpleNamespace(mail=mail_stub),
    )

    app = FastAPI()
    app.include_router(make_activity_api(svc))
    c = TestClient(app)

    ny = c.get("/api/needs-you").json()
    kinds = {i["kind"] for i in ny["items"]}
    assert "review" in kinds
    assert "thread_ask" in kinds
    assert ny["count"] == len(ny["items"])

    rv_item = next(i for i in ny["items"] if i["kind"] == "review")
    assert rv_item["id"] == rv["id"]
    assert rv_item["account"] == "google:work@gmail.com"
    assert rv_item["account_label"] == "Work"

    ask_item = next(i for i in ny["items"] if i["kind"] == "thread_ask")
    assert ask_item["id"] == ask["id"]
    assert ask_item["thread_key"] == f"T-{tref}"
    assert ask_item["options"] == ["Austin", "Denver"]

    # /api/agent/activity shares the exact same needs_you items
    act = c.get("/api/agent/activity").json()
    assert len(act["needs_you"]) == ny["count"]
    assert {i["kind"] for i in act["needs_you"]} == kinds

from fastapi import FastAPI
from fastapi.testclient import TestClient

from kai.cards import CardStore
from kai.errors import install_handlers
from kai.memory import MemoryStore
from kai.search_all import make_search_api, search_all
from kai.store import Store


def setup(tmp_path):
    st = Store(tmp_path / "d.db")
    cards, mem = CardStore(st), MemoryStore(st)
    cards.add("2026-09-25", "news", "Monsoon returns to Kolkata", "Heavy rain likely", category="local")
    cards.add("2026-09-24", "ai", "Tiny reasoning models", "Small models reason well", category="paper")
    mem.add("User is planning a trip to Darjeeling", "goal")
    sid = st.create_session(title="Trip chat")
    st.add_chat(sid, "user", "text", "What should I pack for Darjeeling in October?")
    st.add_chat(sid, "assistant", "text", "Pack warm layers for Darjeeling.")
    st.create_task("web", "me", "write a darjeeling packing list script")
    return st, cards, mem, sid


def test_search_across_all_stores(tmp_path):
    st, cards, mem, sid = setup(tmp_path)
    r = search_all(st, cards, mem, "darjeeling")
    assert [m["text"] for m in r["memories"]] == ["User is planning a trip to Darjeeling"]
    assert len(r["chats"]) == 2 and r["chats"][0]["session"] == sid and "Darjeeling" in r["chats"][0]["snippet"]
    assert r["tasks"][0]["message"].startswith("write a darjeeling")
    assert r["cards"] == []
    assert search_all(st, cards, mem, "monsoon")["cards"][0]["title"].startswith("Monsoon")
    assert r["total"] == 4


def test_empty_and_wildcards_and_limit(tmp_path):
    st, cards, mem, sid = setup(tmp_path)
    assert search_all(st, cards, mem, "  ")["total"] == 0
    assert search_all(st, cards, mem, "100%_")["total"] == 0
    assert len(search_all(st, cards, mem, "darjeeling", limit=1)["chats"]) == 1


def test_dismissed_cards_and_deleted_memories_are_hidden(tmp_path):
    st, cards, mem, sid = setup(tmp_path)
    cards.dismiss(cards.list(q="monsoon")[0]["id"])
    mem.delete(mem.list()[0]["id"])
    assert search_all(st, cards, mem, "monsoon")["cards"] == [] and search_all(st, cards, mem, "darjeeling")["memories"] == []


def test_api_and_page(tmp_path):
    st, cards, mem, sid = setup(tmp_path)
    app = FastAPI()
    install_handlers(app)
    app.include_router(make_search_api(st, cards, mem))
    c = TestClient(app)
    assert c.get("/api/search?q=darjeeling").json()["total"] == 4

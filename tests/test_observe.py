"""PD-50 / DB-P1: observe() - sensitive filter, episodic write, entity tags, optional goal alignment, idempotent."""
import json

import pytest
from tests.test_docrag import emb

from kai.docrag import DocIndex
from kai.entities import EntityStore
from kai.memory_cortex import MemoryCortex
from kai.observe import Observer
from kai.store import Store


@pytest.fixture
def env(tmp_path):
    st = Store(tmp_path / "d.db")
    cx, es = MemoryCortex(st), EntityStore(st)

    async def ask(kind, prompt):
        return json.dumps({"entities": [{"name": "Meesho", "type": "org", "aliases": []}, {"name": "Anita", "type": "person", "aliases": []}]})
    return st, cx, es, Observer(st, cx, es, ask=ask)


def episodes(st):
    return [dict(r) for r in st.conn.execute("select * from cortex_memory where kind='episodic'")]


async def test_same_ref_twice_writes_once(env):
    st, cx, es, ob = env
    a = await ob.observe("mail", "mail", "Anita from Meesho sent the signed offer letter", {"ref": "m1", "title": "Offer letter"})
    b = await ob.observe("mail", "mail", "Anita from Meesho sent the signed offer letter", {"ref": "m1"})
    assert a["status"] == "observed" and b["status"] == "duplicate"
    assert len(episodes(st)) == 1
    assert st.conn.execute("select count(*) n from cortex_entity").fetchone()["n"] == 2


async def test_secret_text_not_stored(env):
    st, cx, es, ob = env
    r = await ob.observe("chat", "chat", "my password is hunter2 and my card number is 4111 1111 1111 1111", {"ref": "c1"})
    assert r["status"] == "skipped" and r["reason"] == "sensitive"
    assert episodes(st) == []
    assert "hunter2" not in json.dumps([dict(x) for x in st.conn.execute("select * from observed")])
    assert (await ob.observe("chat", "chat", "my password is hunter2", {"ref": "c1"}))["status"] == "duplicate"   # not retried


async def test_episode_carries_entity_tags(env):
    st, cx, es, ob = env
    r = await ob.observe("browser", "browser", "Meesho listing page shows Anita as the seller", {"ref": "b1", "title": "Listing"})
    assert {e["name"] for e in r["entities"]} == {"Meesho", "Anita"}
    tags = ob.entities_of(r["episode_id"])
    assert {t["name"] for t in tags} == {"Meesho", "Anita"}
    assert ob.episodes_for(es.find("Anita")["id"])[0]["id"] == r["episode_id"]


async def test_goal_alignment_is_optional_and_recorded(env):
    st, cx, es, _ = env
    ob = Observer(st, cx, es, ask=None, align=lambda text: 7 if "invoice" in text else None)
    a = await ob.observe("mail", "mail", "Please send the Anita Sharma invoice today", {"ref": "m2"})
    b = await ob.observe("mail", "mail", "Lunch on Friday?", {"ref": "m3"})
    assert a["goal_id"] == 7 and b["goal_id"] is None


async def test_files_and_mail_are_indexed_for_search(env):
    st, cx, es, _ = env
    docs = DocIndex(st, emb)
    ob = Observer(st, cx, es, ask=None, docs=docs)
    await ob.observe("file", "file", "The lease says monthly rent is 42000 rupees. " * 5, {"ref": "lease.txt", "title": "lease.txt"})
    await ob.observe("chat", "chat", "short chat line about nothing in particular here", {"ref": "c2"})
    assert [d["name"] for d in docs.docs()] == ["file:lease.txt"]


async def test_empty_text_is_rejected_cleanly(env):
    st, cx, es, ob = env
    assert (await ob.observe("chat", "chat", "   ", {"ref": "x"}))["status"] == "skipped"

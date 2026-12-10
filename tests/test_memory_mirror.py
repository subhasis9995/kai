"""PD-12 / DB-M3: Memorizer ADD/UPDATE/DELETE mirror into cortex semantic."""
import json

from tests.test_memory import LLM, F, emb

from kai.audit import Audit
from kai.brain import Brain
from kai.memory import Memorizer, MemoryStore
from kai.memory_cortex import MemoryCortex
from kai.store import Store


def mk(tmp_path, script):
    st = Store(tmp_path / "d.db")
    ms, cx = MemoryStore(st, embed=emb), MemoryCortex(st)
    return Memorizer(ms, LLM(script), Audit(st), cortex=cx), ms, cx


def rows(cx):
    return [dict(r) for r in cx.st.conn.execute("select * from cortex_memory order by id")]


def test_add_mirrors_one_current_triple(tmp_path):
    m, ms, cx = mk(tmp_path, {"memory_extract": [F(("User lives in Kolkata", "fact"))], "memory_update": []})
    assert m.learn("I live in Kolkata for years") == 1
    r = rows(cx)
    assert len(r) == 1 and r[0]["kind"] == "semantic" and r[0]["object"] == "User lives in Kolkata" and r[0]["deprecated_at"] is None


def test_update_leaves_one_current_one_superseded(tmp_path):
    script = {"memory_extract": [F(("User lives in Kolkata", "fact")), F(("User lives in Kolkata near Salt Lake", "fact"))],
              "memory_update": []}
    m, ms, cx = mk(tmp_path, script)
    m.learn("I live in Kolkata for years")
    mid = ms.list()[0]["id"]
    script["memory_update"] = [json.dumps({"ops": [{"fact": 1, "event": "UPDATE", "target": mid, "text": "User lives in Kolkata near Salt Lake"}]})]
    m.learn("I live in Kolkata near Salt Lake")
    r = rows(cx)
    cur = [x for x in r if x["deprecated_at"] is None]
    old = [x for x in r if x["deprecated_at"]]
    assert len(cur) == 1 and len(old) == 1 and old[0]["superseded_by"] == cur[0]["id"] and "Salt Lake" in cur[0]["object"]


def test_delete_deprecates(tmp_path):
    script = {"memory_extract": [F(("User lives in Kolkata", "fact")), F(("User lives in Pune", "fact"))], "memory_update": []}
    m, ms, cx = mk(tmp_path, script)
    m.learn("I live in Kolkata for years")
    mid = ms.list()[0]["id"]
    script["memory_update"] = [json.dumps({"ops": [{"fact": 1, "event": "DELETE", "target": mid, "text": ""}]})]
    m.learn("I live in Pune now, not Kolkata")
    assert all(x["deprecated_at"] for x in rows(cx))


def test_brain_returns_mirrored_fact_once(tmp_path):
    m, ms, cx = mk(tmp_path, {"memory_extract": [F(("User lives in Kolkata", "fact"))], "memory_update": []})
    m.learn("I live in Kolkata for years")
    out = Brain(ms, cx, emb).recall("lives Kolkata", k=5)
    assert len(out) == 1 and out[0]["source"] == "memory"


def test_no_cortex_still_works(tmp_path):
    st = Store(tmp_path / "d.db")
    ms = MemoryStore(st, embed=emb)
    m = Memorizer(ms, LLM({"memory_extract": [F(("User likes tea", "preference"))], "memory_update": []}), Audit(st))
    assert m.learn("I really like tea a lot") == 1

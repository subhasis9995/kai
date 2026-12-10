import json
import re
import zlib

import pytest

from kai.audit import Audit
from kai.errors import NotFound, ProviderDown, Validation
from kai.gateway_llm import Reply
from kai.memory import Memorizer, MemoryStore
from kai.store import Store


def emb(text):
    """Deterministic word-bag embedding: similar wording -> similar vector."""
    v = [0.0] * 4096
    for w in re.findall(r"[a-z0-9]+", text.lower()):
        v[zlib.crc32(w.encode()) % 4096] += 1.0
    return "test", v


class LLM:
    def __init__(self, script):
        self.script, self.calls = script, []

    def ask(self, kind, prompt, **kw):
        self.calls.append((kind, prompt))
        v = self.script[kind]
        v = v.pop(0) if isinstance(v, list) else v
        if isinstance(v, Exception):
            raise v
        return Reply(v, "local", "local", "m", 10, 10, 1)


def F(*facts):
    return json.dumps({"facts": [{"text": t, "kind": k, "confidence": 0.9} for t, k in facts]})


def mk(tmp_path, script):
    st = Store(tmp_path / "d.db")
    ms = MemoryStore(st, embed=emb)
    au = Audit(st)
    return Memorizer(ms, LLM(script), au), ms, st, au


def test_store_crud_pin_delete_and_list(tmp_path):
    ms = MemoryStore(Store(tmp_path / "d.db"), embed=emb)
    a = ms.add("User lives in Kolkata", "fact")
    b = ms.add("User prefers concise answers", "preference")
    ms.pin(b, True)
    assert [m["id"] for m in ms.list()] == [b, a]  # pinned first
    ms.update(a, "User lives in Howrah")
    assert ms.get(a)["text"] == "User lives in Howrah"
    ms.delete(a)
    assert [m["id"] for m in ms.list()] == [b] and len(ms.list(include_deleted=True)) == 2
    assert [m["id"] for m in ms.list(q="concise")] == [b]
    with pytest.raises(NotFound):
        ms.get(999)
    with pytest.raises(Validation):
        ms.add("", "fact")
    with pytest.raises(Validation):
        ms.add("x", "nonsense-kind")


def test_add_is_idempotent_for_identical_text(tmp_path):
    ms = MemoryStore(Store(tmp_path / "d.db"), embed=emb)
    assert ms.add("User likes chai", "preference") == ms.add("user likes chai ", "preference")
    assert len(ms.list()) == 1


def test_recall_topk_pinned_and_touch(tmp_path):
    ms = MemoryStore(Store(tmp_path / "d.db"), embed=emb)
    ms.add("User is planning a trip to Darjeeling in October", "goal")
    ms.add("User follows Indian stock market news", "habit")
    ms.add("User prefers Bengali sweets", "preference")
    p = ms.add("User's name is Sam", "fact")
    ms.pin(p, True)
    got = ms.recall("plan the Darjeeling trip", k=2)
    texts = [g["text"] for g in got]
    assert any("Darjeeling" in t for t in texts) and any("Sam" in t for t in texts)  # relevant + pinned
    assert ms.get(got[0]["id"])["use_count"] >= 1
    assert ms.recall("anything", k=0) == []


def test_context_block_and_claude_sharing_toggle(tmp_path):
    ms = MemoryStore(Store(tmp_path / "d.db"), embed=emb)
    ms.add("User is planning a trip to Darjeeling", "goal")
    c = ms.context("Darjeeling trip")
    assert c.startswith("What you know about the user") and "Darjeeling" in c
    assert ms.context("Darjeeling trip", for_claude=True) == ""  # off by default: never leaves the machine
    ms.set_share_with_claude(True)
    assert "Darjeeling" in ms.context("Darjeeling trip", for_claude=True)
    assert ms.context("zzz nothing relevant qqq") == "" or "Darjeeling" not in ms.context("zzz nothing relevant qqq")


def test_extract_adds_new_fact_without_update_call(tmp_path):
    m, ms, st, au = mk(tmp_path, {"memory_extract": [F(("User lives in Kolkata", "fact"))]})
    n = m.learn("I live in Kolkata and love football", source="chat:1")
    assert n == 1 and [x["text"] for x in ms.list()] == ["User lives in Kolkata"]
    assert m.llm.calls and all(k != "memory_update" for k, _ in m.llm.calls)
    assert au.query(action="memory.learn")[0]["meta"]["added"] == 1


def test_ungrounded_fact_is_dropped(tmp_path):
    m, ms, *_ = mk(tmp_path, {"memory_extract": [F(("User has a daughter named Riya who studies medicine", "fact"))]})
    assert m.learn("What is the weather in Pune today?") == 0 and ms.list() == []


def test_sensitive_facts_are_never_stored(tmp_path):
    m, ms, *_ = mk(tmp_path, {"memory_extract": [F(("User's bank password is hunter2 for the account", "fact"),
                                                    ("User card number 4111 1111 1111 1111", "fact"))]})
    assert m.learn("my bank password is hunter2 and card number 4111 1111 1111 1111") == 0
    assert ms.list() == []


def test_similar_existing_goes_through_reconcile_none_update_delete(tmp_path):
    script = {"memory_extract": [F(("User lives in Kolkata", "fact")), F(("User lives in Kolkata near Salt Lake", "fact")),
                                 F(("User lives in Pune", "fact"))],
              "memory_update": []}
    m, ms, *_ = mk(tmp_path, script)
    mid = ms.add("User lives in Kolkata", "fact")
    script["memory_update"] = [json.dumps({"ops": [{"fact": 1, "event": "NONE", "target": mid, "text": ""}]}),
                               json.dumps({"ops": [{"fact": 1, "event": "UPDATE", "target": mid, "text": "User lives in Kolkata near Salt Lake"}]}),
                               json.dumps({"ops": [{"fact": 1, "event": "DELETE", "target": mid, "text": ""},
                                                   {"fact": 1, "event": "ADD", "target": None, "text": "User lives in Pune"}]})]
    assert m.learn("I live in Kolkata") == 0 and len(ms.list()) == 1  # NONE: already known
    assert m.learn("I live in Kolkata near Salt Lake") == 1 and ms.get(mid)["text"].endswith("Salt Lake")
    m.learn("I live in Pune now")  # contradiction: delete old + add new
    assert [x["text"] for x in ms.list()] == ["User lives in Pune"] and ms.get(mid)["deleted"] == 1


def test_bad_update_target_and_garbage_json_are_ignored(tmp_path):
    script = {"memory_extract": [F(("User likes tea", "preference")), "not json"],
              "memory_update": [json.dumps({"ops": [{"fact": 1, "event": "UPDATE", "target": 4242, "text": "x"}]})]}
    m, ms, *_ = mk(tmp_path, script)
    ms.add("User likes tea a lot", "preference")
    m.learn("I like tea")  # unknown target: nothing crashes, nothing invented
    assert len(ms.list()) == 1
    assert m.learn("hello there") == 0


def test_llm_failure_never_raises(tmp_path):
    m, ms, st, au = mk(tmp_path, {"memory_extract": [ProviderDown("down")]})
    assert m.learn("I love hiking in the Himalayas every year") == 0
    assert au.query(action="memory.learn", outcome="fail")


def test_skip_commands_and_tiny_messages(tmp_path):
    m, ms, *_ = mk(tmp_path, {"memory_extract": [F(("x y z", "fact"))]})
    assert m.learn("/task build a thing") == 0 and m.learn("ok") == 0
    assert m.llm.calls == []


def test_learner_runs_in_background_and_flushes(tmp_path):
    from kai.memory import Learner
    m, ms, st, au = mk(tmp_path, {"memory_extract": [F(("User loves hiking in the Himalayas", "habit"))]})
    ln = Learner(m)
    ln.submit("s1", "I love hiking in the Himalayas every year", None)
    ln.flush()
    assert [x["text"] for x in ms.list()] == ["User loves hiking in the Himalayas"]

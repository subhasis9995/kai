"""PMS-04 / MS-06: triage is computed once per message and saved - rules at insert, local LLM in the background with topics."""
import json
from types import SimpleNamespace

from kai.google.mailstore import MailStore
from kai.google.mailtriage import MailTriage
from kai.store import Store

A = "google:me@x.com"


def msg(i, frm="Alice <alice@acme.com>", subject="Hello", snippet="", **kw):
    return {"id": f"m{i}", "thread_id": f"t{i}", "from": frm, "to": "me@x.com", "subject": subject, "snippet": snippet,
            "date_ts": 1000 + i, "labels": ["INBOX", "UNREAD"], **kw}


class FakeLLM:
    def __init__(self, reply=None):
        self.calls, self.reply = [], reply

    async def ask(self, kind, prompt, **kw):
        self.calls.append((kind, kw, prompt))
        data = json.loads(prompt.split("Emails:\n", 1)[1])
        if self.reply is not None:
            return SimpleNamespace(text=self.reply)
        return SimpleNamespace(text=json.dumps([{"id": d["id"], "category": "needs_reply", "urgency": "high", "is_action_item": True,
                                                 "reason": "asks you something", "summary": f"about {d['subject']}",
                                                 "topics": ["Invoice", "payment", "invoice", "x" * 40, "a", "b"]} for d in data]))


def make(tmp_path, llm=None):
    st = Store(tmp_path / "t.db")
    ms = MailStore(st)
    return ms, MailTriage(ms, lambda: llm), st


async def test_rules_run_at_insert_and_survive_a_restart(tmp_path):
    ms, tr, st = make(tmp_path)
    ms.upsert_messages(A, [msg(1, frm="Shop <deals@shop.com>", subject="50% off flash sale"), msg(2, subject="Can you review this?")])
    await tr.ensure_rules(A, ["m1", "m2"])
    assert ms.triage_get(A, "m1")["category"] == "promotional" and ms.triage_get(A, "m1")["source"] == "rules"
    assert ms.triage_get(A, "m2")["category"] == "needs_reply"
    again = MailStore(st)                                            # a restart: nothing in memory
    assert again.triage_get(A, "m2")["category"] == "needs_reply"


async def test_the_llm_improves_each_message_once_and_adds_topics(tmp_path):
    llm = FakeLLM()
    ms, tr, _ = make(tmp_path, llm)
    ms.upsert_messages(A, [msg(1, subject="Invoice 7 question?"), msg(2, subject="Lunch?")])
    await tr.ensure_rules(A, ["m1", "m2"])
    n = await tr.drain()
    t = ms.triage_get(A, "m1")
    assert n == 2 and t["source"] == "llm" and t["urgency"] == "high" and t["summary"] == "about Invoice 7 question?"
    assert t["topics"] == ["invoice", "payment", "x" * 24]           # lowercased, de-duplicated, trimmed, at most three
    assert llm.calls[0][0] == "mail_triage" and llm.calls[0][1]["tier"] == "local" and llm.calls[0][1]["feature"] == "mail_triage"
    assert await tr.drain() == 0 and len(llm.calls) == 1             # nothing left to do, no second call


async def test_batches_of_twelve(tmp_path):
    llm = FakeLLM()
    ms, tr, _ = make(tmp_path, llm)
    ms.upsert_messages(A, [msg(i, subject=f"Question {i}?") for i in range(1, 31)])
    await tr.ensure_rules(A, [f"m{i}" for i in range(1, 31)])
    assert await tr.drain() == 30
    sizes = [len(json.loads(c[2].split("Emails:\n", 1)[1])) for c in llm.calls]
    assert sizes == [12, 12, 6]


async def test_obvious_automated_mail_never_goes_to_the_llm(tmp_path):
    llm = FakeLLM()
    ms, tr, _ = make(tmp_path, llm)
    ms.upsert_messages(A, [msg(1, frm="noreply@bank.com", subject="Your statement")])
    await tr.ensure_rules(A, ["m1"])
    assert await tr.drain() == 0 and llm.calls == []
    assert ms.triage_get(A, "m1")["category"] == "no_reply"


async def test_bad_llm_output_keeps_the_rules_result_and_gives_up_after_three_tries(tmp_path):
    llm = FakeLLM(reply="not json at all")
    ms, tr, _ = make(tmp_path, llm)
    ms.upsert_messages(A, [msg(1, subject="Can you help?")])
    await tr.ensure_rules(A, ["m1"])
    for _ in range(5):
        await tr.drain()
    assert len(llm.calls) == 3 and ms.triage_get(A, "m1")["source"] == "rules" and ms.triage_get(A, "m1")["category"] == "needs_reply"


async def test_no_llm_available_leaves_rules_and_does_not_burn_attempts(tmp_path):
    ms, tr, _ = make(tmp_path, None)
    ms.upsert_messages(A, [msg(1, subject="Can you help?")])
    await tr.ensure_rules(A, ["m1"])
    assert await tr.drain() == 0
    tr.llm_fn = lambda: FakeLLM()
    assert await tr.drain() == 1


async def test_a_changed_subject_or_snippet_is_triaged_again(tmp_path):
    ms, tr, _ = make(tmp_path, FakeLLM())
    ms.upsert_messages(A, [msg(1, subject="Lunch?")])
    await tr.ensure_rules(A, ["m1"])
    await tr.drain()
    assert ms.triage_get(A, "m1")["source"] == "llm"
    await tr.ensure_rules(A, ["m1"])                                  # unchanged: untouched
    assert ms.triage_get(A, "m1")["source"] == "llm"
    ms.upsert_messages(A, [msg(1, subject="50% off flash sale", frm="Shop <deals@shop.com>")])
    await tr.ensure_rules(A, ["m1"])
    t = ms.triage_get(A, "m1")
    assert t["source"] == "rules" and t["category"] == "promotional"


async def test_dismissed_or_archived_mail_is_not_sent_to_the_llm(tmp_path):
    llm = FakeLLM()
    ms, tr, _ = make(tmp_path, llm)
    ms.upsert_messages(A, [msg(1, subject="Question?"), msg(2, subject="Question 2?")])
    await tr.ensure_rules(A, ["m1", "m2"])
    ms.set_fields(A, "m1", dismissed=1)
    ms.set_fields(A, "m2", labels=["UNREAD"])                         # archived
    assert await tr.drain() == 0 and llm.calls == []

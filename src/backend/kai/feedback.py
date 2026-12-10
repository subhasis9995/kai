"""Feedback capture (DB-L1): thumbs / 'wrong' / 'edit' signals on chat answers, runs and cards, kept with the run id, tier
and tools so later learning (PD-22, PD-24, PD-72) can tell which behaviour earned them. Table is `brain_feedback`
(the older `feedback` table is task verdicts)."""
from __future__ import annotations

import datetime
import json
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

from .api_util import A
from .llm import aw
from .store import dbcall

SIGNALS = ("up", "down", "edit", "wrong")
SCHEMA = """
create table if not exists brain_feedback(
  id integer primary key autoincrement, ts text not null, target text not null, ref text not null, signal text not null,
  note text not null default '', run_id text, tier text, tools text not null default '[]');
create index if not exists brain_feedback_ref on brain_feedback(target, ref);
"""


class FeedbackIn(BaseModel):
    target: Literal["answer", "run", "card"]
    id: str
    signal: Literal["up", "down", "edit", "wrong"]
    note: str = ""
    run_id: str | None = None
    tier: str | None = None
    tools: list[str] = []


CORRECTIONS = ("down", "wrong", "edit")


class FeedbackStore:
    def __init__(self, store, on_correction=None):
        self.st = store
        # AG-15: async `(target, ref, signal)` hook run after a down/wrong/edit signal is stored (the brain reflects on that journey)
        self.on_correction = on_correction
        store.conn.executescript(SCHEMA)

    @staticmethod
    def _row(r):
        d = dict(r)
        d["tools"] = json.loads(d["tools"] or "[]")
        return d

    @dbcall
    def add(self, target, ref, signal, note="", run_id=None, tier=None, tools=()) -> dict:
        with self.st.conn:
            c = self.st.conn.execute(
                "insert into brain_feedback(ts,target,ref,signal,note,run_id,tier,tools) values(?,?,?,?,?,?,?,?)",
                (datetime.datetime.now(datetime.UTC).isoformat(), target, str(ref), signal, note[:500], run_id, tier, json.dumps(list(tools))))
        return self._row(self.st.conn.execute("select * from brain_feedback where id=?", (c.lastrowid,)).fetchone())

    @dbcall
    def list(self, signal=None, limit=200) -> list[dict]:
        sql, a = "select * from brain_feedback" + (" where signal=?" if signal else "") + " order by id desc limit ?", ([signal] if signal else []) + [limit]
        return [self._row(r) for r in self.st.conn.execute(sql, a)]

    @dbcall
    def latest(self, target, ref) -> dict | None:
        r = self.st.conn.execute("select * from brain_feedback where target=? and ref=? order by id desc limit 1", (target, str(ref))).fetchone()
        return self._row(r) if r else None

    @dbcall
    def stats(self) -> dict:
        out = dict.fromkeys(SIGNALS, 0)
        for r in self.st.conn.execute("select signal, count(*) n from brain_feedback group by signal"):
            out[r["signal"]] = r["n"]
        return {**out, "total": sum(out.values())}


def make_feedback_api(fb, audit, store) -> APIRouter:
    r = APIRouter()
    f, aud = A(fb), A(audit)

    @r.post("/api/feedback")
    async def post(b: FeedbackIn):
        tier, tools = b.tier, list(b.tools)
        if b.target == "answer" and (tier is None or not tools) and b.id.isdigit():   # fill from the answer's own chat meta
            m = await A(store).get_chat_message(int(b.id))
            meta = (m or {}).get("meta") or {}
            tier = tier or meta.get("tier")
        row = await f.add(b.target, b.id, b.signal, b.note, b.run_id, tier, tools)
        await aud.record("user", "feedback", f"{b.target}:{b.id}", meta={"signal": b.signal})
        hook = getattr(fb, "on_correction", None)
        if hook is not None and b.signal in CORRECTIONS:   # AG-15: the journey of that answer/run reflects (never raises; daily cap applies)
            await aw(hook(b.target, b.id, b.signal))
        return row

    @r.get("/api/feedback")
    async def get(target: str, id: str):
        return await f.latest(target, id) or {}

    @r.get("/api/feedback/stats")
    async def stats():
        return await f.stats()

    return r

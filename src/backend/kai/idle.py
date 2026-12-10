"""Idle brain (A-B1): when you have been away from chat and tasks for a while, drop one useful idea card.

Quiet by design: active hours only, a small daily cap, a minimum gap, no ideas during a budget stop, and topics you
dismiss get less weight over time. Ideas come from your interests, goals and recent topics; the local model writes them."""
import asyncio
import datetime
import inspect
import json
import logging
import random
import re
import time
from zoneinfo import ZoneInfo

from . import aio
from .errors import AppError
from .store import dbcall

log = logging.getLogger("kai.idle")
# PO-65 (ADR-015): off by default - ideas come from the explorer (fresh outside signals), not from recent chat topics
DEFAULTS = {"enabled": False, "minutes": 45, "max_per_day": 3, "gap_minutes": 60, "from": "08:00", "to": "21:00"}
W_MIN, W_MAX = 0.1, 3.0


def _utc_now():
    return datetime.datetime.now(datetime.UTC)


class IdleBrain:
    def __init__(self, store, cards, memory, profile, llm, budgets, audit, clock=_utc_now, rng=None):
        self.st, self.cards, self.memory, self.profile, self.llm = store, cards, memory, profile, llm
        self.budgets, self.audit, self.clock, self.rng = budgets, audit, clock, rng or random.Random()

    def _cfg(self, k):
        return self.st.get_setting(f"idle.{k}", DEFAULTS[k.replace("idle.", "")] if k in DEFAULTS else None)

    # ----------------------------------------------------------------- weights
    @dbcall
    def weights(self) -> dict:
        return self.st.get_setting("idle.weights", {}) or {}

    @dbcall
    def feedback(self, card: dict, action: str):
        if card.get("kind") != "idea" or not card.get("category"):
            return
        w, key = self.weights(), card["category"].lower()
        cur = w.get(key, 1.0)
        w[key] = max(W_MIN, min(W_MAX, cur * (0.6 if action == "dismiss" else 1.3 if action == "star" else 1.0)))
        self.st.set_setting("idle.weights", w)

    def _topics(self):
        p = self.profile.get()
        topics = [t for t in p.interests if t.strip()]
        topics += [m["text"].replace("User ", "", 1)[:50] for m in self.memory.list(limit=12) if m["kind"] in ("goal", "habit")]
        return list(dict.fromkeys(topics)) or ["something new to learn"]

    @dbcall
    def pick_topic(self) -> str:
        topics, w = self._topics(), self.weights()
        weights = [w.get(t.lower(), 1.0) for t in topics]
        return self.rng.choices(topics, weights=weights, k=1)[0]

    # --------------------------------------------------------------- conditions
    def _last_activity(self):
        r = self.st.conn.execute("select max(ts) t from chat_message").fetchone()["t"]
        cands = [r] if r else []
        t = self.st.conn.execute("select max(coalesce(done_at, created_at)) t from task").fetchone()["t"]
        if t:
            cands.append(t)
        busy = self.st.conn.execute("select count(*) n from task where status not in ('Done','Failed')").fetchone()["n"]
        return (max(datetime.datetime.fromisoformat(c) if "T" in c else datetime.datetime.fromisoformat(c.replace(" ", "T") + "+00:00")
                    for c in cands) if cands else None), busy

    def _ok_to_run(self, now):
        if not self.st.get_setting("idle.enabled", DEFAULTS["enabled"]):
            return False, "disabled"
        loc = now.astimezone(ZoneInfo(self.profile.get().timezone))
        hhmm = loc.strftime("%H:%M")
        if not (self.st.get_setting("idle.from", DEFAULTS["from"]) <= hhmm < self.st.get_setting("idle.to", DEFAULTS["to"])):
            return False, "outside active hours"
        if self.budgets.status()["level"] == "stop":
            return False, "budget stop"
        last, busy = self._last_activity()
        if busy:
            return False, "task in progress"
        if last is not None:
            if last.tzinfo is None:
                last = last.replace(tzinfo=datetime.UTC)
            if now - last < datetime.timedelta(minutes=self.st.get_setting("idle.minutes", DEFAULTS["minutes"])):
                return False, "recent activity"
        day = loc.date().isoformat()
        todays = self.st.conn.execute("select count(*) n from card where kind='idea' and day=?", (day,)).fetchone()
        if todays["n"] >= self.st.get_setting("idle.max_per_day", DEFAULTS["max_per_day"]):
            return False, "daily cap"
        last_idea = self.st.get_setting("idle.last_at")
        if last_idea and now - datetime.datetime.fromisoformat(last_idea) < datetime.timedelta(
                minutes=self.st.get_setting("idle.gap_minutes", DEFAULTS["gap_minutes"])):
            return False, "gap"
        return True, day

    # --------------------------------------------------------------------- tick
    def _gather(self, now):
        """Blocking part 1 (sqlite): gate checks + prompt inputs. Returns None when not ok to run."""
        ok, info = self._ok_to_run(now)
        if not ok:
            return None
        topic = self.pick_topic()
        recent = [r["content"][:120] for r in self.st.conn.execute(
            "select content from chat_message where role='user' and kind='text' and content not like '/%' order by id desc limit 5")]
        mem = "\n".join(f"- {m['text']}" for m in self.memory.list(limit=8))
        prompt = (f"{self.profile.context()}\n\nFocus topic for this idea: {topic}\n\nWhat you know about the user:\n{mem or '(nothing yet)'}"
                  f"\n\nRecent things they asked:\n" + "\n".join(f"- {r}" for r in recent))
        return info, topic, prompt

    def _store_idea(self, day, topic, d, now, t0):
        n = self.st.conn.execute("select count(*) n from card where kind='idea' and day=?", (day,)).fetchone()["n"] + 1
        cid = self.cards.add(day=day, kind="idea", title=str(d["title"])[:70], body=str(d["body"])[:600],
                             category=str(d.get("topic") or topic)[:30], tier="local", uid=f"idea:{day}:{n}")
        self.st.set_setting("idle.last_at", now.isoformat())
        self.audit.record("system", "idle.idea", str(cid), "ok", None, (time.monotonic() - t0) * 1000)
        return cid

    @aio.dual
    async def tick(self):
        """Maybe create one idea card. Returns the card id or None. Never raises (cancellation propagates)."""
        now = self.clock()
        try:
            t0 = time.monotonic()
            got = await aio.run_blocking(self._gather, now)
            if got is None:
                return None
            day, topic, prompt = got
            raw = (await self.llm.ask("idea", prompt, feature="idle", ref=f"idle:{day}")).text
            m = re.search(r"\{.*\}", raw, re.S)
            d = json.loads(m.group(0)) if m else None
            if not d or not str(d.get("title", "")).strip() or not str(d.get("body", "")).strip():
                raise ValueError("idea reply was not usable")
            return await aio.run_blocking(self._store_idea, day, topic, d, now, t0)
        except AppError as e:
            await aio.run_blocking(self.audit.record, "system", "idle.idea", "-", "fail", e.code)
        except Exception as e:  # noqa: BLE001 - an idea is optional; never disturb the app
            log.warning("idle idea failed: %s", type(e).__name__)
            await aio.run_blocking(self.audit.record, "system", "idle.idea", "-", "fail", "BAD_OUTPUT")
        return None

    @aio.dual
    async def loop(self, stop=lambda: False, interval=60, sleeper=None):
        """Tick until `stop()`. `sleeper(interval)` may be async, or sync (run off the loop, e.g. Event.wait)."""
        while not stop():
            await self.tick()
            if stop():
                break
            if sleeper is None:
                await asyncio.sleep(interval)
            elif inspect.iscoroutinefunction(sleeper):
                await sleeper(interval)
            else:
                await aio.run_blocking(sleeper, interval)

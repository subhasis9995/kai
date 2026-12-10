"""The mandate of a pursued thread (PTR-20, SPEC-threads THR-2 and THR-3).

A thread that is pursued keeps its mandate on the `goal` facet: how it is pursued (shape, why, autonomy 0-4, weekly budget, never-rules,
cadence, what wakes it), what "done" means (`goal_criterion`), what happens next (`plan_step`, which replaces milestones) and what Kai is
waiting to hear (`goal_ask`). Every change is an entry in the thread's chain, so the mandate is as auditable as the rest of the thread.

Health is derived, never stored: `needs_you` (an open ask) > `blocked` (a step failed twice, a tool is degraded, the weekly budget is used up)
> `drifting` (no move for two cadences, or three wakes with nothing to do) > `moving`. Column names avoid `status` on purpose (work-board guard)."""
from __future__ import annotations

import datetime
import json

from ..automation.goals import _date
from ..errors import NotFound, Validation
from ..store import dbcall, ensure_column
from . import chain

SCHEMA = """
create table if not exists goal_criterion(
  id integer primary key autoincrement, goal_id integer not null, text text not null, kind text not null default 'evidence',
  met_at text not null default '', evidence_ref text not null default '', met_by text not null default '', ord integer not null default 0);
create index if not exists goal_criterion_goal on goal_criterion(goal_id);
create table if not exists plan_step(
  id integer primary key autoincrement, goal_id integer not null, title text not null, state text not null default 'next',
  owner text not null default 'either', by_date text not null default '', run_id text not null default '', origin text not null default 'user',
  ord integer not null default 0, fails integer not null default 0, updated_at text not null default '');
create index if not exists plan_step_goal on plan_step(goal_id);
create table if not exists goal_ask(
  id integer primary key autoincrement, goal_id integer not null, question text not null, options text not null default '[]',
  default_answer text not null default '', answer text not null default '', state text not null default 'open',
  expires_at text not null default '', created_at text not null default '', answered_at text not null default '');
create index if not exists goal_ask_goal on goal_ask(goal_id, state);
"""
GOAL_COLUMNS = (
    ("shape", "text not null default 'pursuit'"), ("why", "text not null default ''"), ("autonomy", "integer not null default 2"),
    ("budget_week", "real not null default 0"), ("never", "text not null default '[]'"), ("prefs", "text not null default '{}'"),
    ("cadence", "text not null default 'off'"), ("wake_on", "text not null default '[]'"), ("review_on", "text not null default ''"),
    ("parked_until", "text not null default ''"), ("next_wake_at", "text not null default ''"), ("noop_streak", "integer not null default 0"))

SHAPES = ("pursuit", "upkeep")
CADENCES = ("off", "daily", "weekly")
CADENCE_DAYS = {"daily": 1, "weekly": 7}
WAKES = ("signal", "drift", "result")
CRITERION_KINDS = ("evidence", "user")
STEP_STATES = ("next", "queued", "running", "done", "dropped")
STEP_OWNERS = ("kai", "user", "either")
STEP_ORIGINS = ("user", "kai")
FIELDS = ("shape", "why", "autonomy", "budget_week", "never", "prefs", "cadence", "wake_on", "review_on", "parked_until", "due")
MAX_STEPS, MAX_CRITERIA, MAX_NEVER, MAX_OPTIONS = 50, 20, 20, 6
MOMENTUM_DAYS = 14
_CTX = {"author", "actor", "via", "session", "message_id"}


def _when(s: str, what: str) -> datetime.datetime:
    try:
        d = datetime.datetime.fromisoformat(s)
    except (ValueError, TypeError) as e:
        raise Validation(f"{what} must be a date and time like 2026-12-31T09:00:00+00:00") from e
    return d if d.tzinfo else d.replace(tzinfo=datetime.UTC)


def _is_move(entry) -> bool:
    return not json.loads(entry["refs"] or "{}").get("failed")


class Mandate:
    def __init__(self, threads):
        """`threads` is the ThreadStore: it owns the connection, the clock, the audit trail and the `goal` rows this extends."""
        self.ts, self.st = threads, threads.st
        self.st.conn.executescript(SCHEMA)
        with self.st.conn:
            for col, decl in GOAL_COLUMNS:
                ensure_column(self.st.conn, "goal", col, decl)

    # ---- plumbing -----------------------------------------------------------------------------------------------------------
    def _goal(self, key, *, required: bool = True):
        row = self.ts._row(key)
        goal = self.st.conn.execute("select * from goal where thread_id=?", (row["id"],)).fetchone()
        if goal is None and required:
            raise Validation(f"{row['title'][:40]!r} has no mandate yet: pursue it first")
        return row, goal

    def _write(self, conn, row, kind: str, text: str, ctx: dict, *, refs: dict | None = None, undo: dict | None = None, ts: str | None = None) -> dict:
        extra = set(ctx) - _CTX
        if extra:
            raise TypeError(f"unexpected arguments: {sorted(extra)}")
        ts = ts or self.ts.clock()
        e = chain.append(conn, row["id"], kind, text, author=ctx.get("author", "user"), actor=ctx.get("actor", "user"), origin=ctx.get("via", "chat"),
                         session=ctx.get("session", ""), message_id=ctx.get("message_id"), refs={"mandate": True, **(refs or {})}, undo=undo, ts=ts)
        conn.execute("update thread set last_activity_at=? where id=?", (ts, row["id"]))
        if ctx.get("session"):
            conn.execute("insert or ignore into thread_conversation(thread_id,session,role,since) values(?,?,?,?)", (row["id"], ctx["session"], "mention", ts))
        return e

    def _audit(self, ctx: dict, row, **meta) -> None:
        self.ts._audit(ctx.get("actor", "user"), "mandate", row, **meta)

    @staticmethod
    def _decode(goal) -> dict:
        return {"shape": goal["shape"], "why": goal["why"], "autonomy": goal["autonomy"], "budget_week": float(goal["budget_week"]),
                "never": json.loads(goal["never"] or "[]"), "prefs": json.loads(goal["prefs"] or "{}"), "cadence": goal["cadence"],
                "wake_on": json.loads(goal["wake_on"] or "[]"), "review_on": goal["review_on"], "parked_until": goal["parked_until"],
                "due": goal["target_date"], "next_wake_at": goal["next_wake_at"], "noop_streak": goal["noop_streak"]}

    # ---- read -----------------------------------------------------------------------------------------------------------------
    @dbcall
    def get(self, key) -> dict | None:
        """The whole mandate of a thread, or None when it has never been pursued."""
        row, goal = self._goal(key, required=False)
        if goal is None:
            return None
        conn, gid = self.st.conn, goal["id"]
        out = self._decode(goal)
        out["criteria"] = [dict(r) for r in conn.execute("select * from goal_criterion where goal_id=? order by ord, id", (gid,))]
        out["steps"] = [dict(r) for r in conn.execute("select * from plan_step where goal_id=? order by ord, id", (gid,))]
        asks = [dict(r) for r in conn.execute("select * from goal_ask where goal_id=? order by id desc limit 20", (gid,))]
        for a in asks:
            a["options"] = json.loads(a["options"] or "[]")
        out["asks"] = list(reversed(asks))
        met = sum(1 for c in out["criteria"] if c["met_at"])
        out["criteria_progress"] = f"{met}/{len(out['criteria'])}"
        live = [s for s in out["steps"] if s["state"] in ("running", "next", "queued")]
        live.sort(key=lambda s: (("running", "next", "queued").index(s["state"]), s["ord"], s["id"]))
        out["next_move"] = live[0] if live else None
        out["health"] = self.health(key)
        return out

    # ---- settings -------------------------------------------------------------------------------------------------------------
    @staticmethod
    def _norm(field: str, value):
        if field == "shape" and value not in SHAPES:
            raise Validation(f"shape must be one of {SHAPES}")
        if field == "cadence" and value not in CADENCES:
            raise Validation(f"cadence must be one of {CADENCES}")
        if field == "why":
            if not isinstance(value, str) or len(value) > 2000:
                raise Validation("why is text of at most 2000 characters")
        if field == "autonomy" and (isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 4):
            raise Validation("autonomy is a whole number from 0 to 4")
        if field == "budget_week":
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
                raise Validation("budget_week is an amount of 0 or more (0 = no cap)")
            value = float(value)
        if field == "never":
            if not (isinstance(value, list) and all(isinstance(v, str) and v.strip() and len(v) <= 200 for v in value)) or len(value) > MAX_NEVER:
                raise Validation(f"never is a list of at most {MAX_NEVER} short rules")
            value = [v.strip() for v in value]
        if field == "wake_on" and not (isinstance(value, list) and all(v in WAKES for v in value)):
            raise Validation(f"wake_on is a list drawn from {WAKES}")
        if field == "prefs" and not isinstance(value, dict):
            raise Validation("prefs is an object")
        if field in ("review_on", "parked_until", "due"):
            value = _date(value or "", field)
        return value

    @dbcall
    def configure(self, key, **fields) -> dict:
        """Change the mandate's settings. Each changed field is an `edit` entry with its before, after and how to undo it."""
        ctx = {k: fields.pop(k) for k in list(fields) if k in _CTX}
        unknown = set(fields) - set(FIELDS)
        if unknown:
            raise Validation(f"unknown mandate settings: {sorted(unknown)}")
        norm = {f: self._norm(f, v) for f, v in fields.items()}
        conn = self.st.conn
        with conn:
            row, goal = self._goal(key)
            cur = self._decode(goal)
            changed = {f: v for f, v in norm.items() if v != cur[f]}
            if changed:
                now = self.ts.clock()
                for f, v in changed.items():
                    col = "target_date" if f == "due" else f
                    conn.execute(f"update goal set {col}=?, updated_at=? where id=?",  # noqa: S608 - column names come from the fixed FIELDS tuple
                                 (json.dumps(v, ensure_ascii=False) if f in ("never", "prefs", "wake_on") else v, now, goal["id"]))
                    short = len(json.dumps(v, ensure_ascii=False)) <= 200 and len(json.dumps(cur[f], ensure_ascii=False)) <= 200
                    refs = {"field": f, "before": cur[f], "after": v} if short else {"field": f, "before_len": len(str(cur[f])), "after_len": len(str(v))}
                    self._write(conn, row, "edit", f"mandate {f} changed", ctx, refs=refs, undo={"mandate": {f: cur[f]}}, ts=now)
        if changed:
            self._audit(ctx, row, fields=",".join(changed))
        return self.get(key)

    @dbcall
    def set_wake(self, key, *, next_wake_at: str | None = None, noop_streak: int | None = None) -> None:
        """The heartbeat's own bookkeeping (when to wake next, how many wakes found nothing). Not a timeline entry: it happens often."""
        row, goal = self._goal(key)
        sets, args = [], []
        if next_wake_at is not None:
            if next_wake_at:
                _when(next_wake_at, "next_wake_at")
            sets.append("next_wake_at=?")
            args.append(next_wake_at)
        if noop_streak is not None:
            if isinstance(noop_streak, bool) or not isinstance(noop_streak, int) or noop_streak < 0:
                raise Validation("noop_streak is a whole number of 0 or more")
            sets.append("noop_streak=?")
            args.append(noop_streak)
        if sets:
            with self.st.conn:
                self.st.conn.execute(f"update goal set {', '.join(sets)} where id=?", (*args, goal["id"]))  # noqa: S608 - fixed column names

    # ---- done-when criteria ---------------------------------------------------------------------------------------------------
    @dbcall
    def add_criterion(self, key, text: str, kind: str = "evidence", **ctx) -> dict:
        text = (text or "").strip()
        if not text or len(text) > 300:
            raise Validation("a criterion is 1 to 300 characters")
        if kind not in CRITERION_KINDS:
            raise Validation(f"criterion kind must be one of {CRITERION_KINDS}")
        conn = self.st.conn
        with conn:
            row, goal = self._goal(key)
            n = conn.execute("select count(*) n from goal_criterion where goal_id=?", (goal["id"],)).fetchone()["n"]
            if n >= MAX_CRITERIA:
                raise Validation(f"at most {MAX_CRITERIA} criteria")
            cid = conn.execute("insert into goal_criterion(goal_id,text,kind,ord) values(?,?,?,?)", (goal["id"], text, kind, n)).lastrowid
            self._write(conn, row, "edit", f"done when: {text}", ctx, refs={"criterion": cid, "op": "add", "kind": kind})
        self._audit(ctx, row, op="criterion_add")
        return dict(conn.execute("select * from goal_criterion where id=?", (cid,)).fetchone())

    @dbcall
    def meet_criterion(self, key, criterion_id: int, *, met: bool = True, evidence_ref: str = "", by: str = "user", **ctx) -> dict:
        """Mark a criterion met or not met. An `evidence` criterion needs a reference to what proves it; a `user` criterion only the user can meet."""
        conn = self.st.conn
        with conn:
            row, goal = self._goal(key)
            c = conn.execute("select * from goal_criterion where id=? and goal_id=?", (int(criterion_id), goal["id"])).fetchone()
            if c is None:
                raise NotFound(f"criterion {criterion_id} not found")
            ctx.setdefault("author", "user" if by == "user" else "kai")
            now = self.ts.clock()
            if met:
                if c["kind"] == "evidence" and not evidence_ref.strip():
                    raise Validation("an evidence criterion needs a reference to what proves it")
                if c["kind"] == "user" and by != "user":
                    raise Validation("only the user can say this one is met")
                conn.execute("update goal_criterion set met_at=?, evidence_ref=?, met_by=? where id=?", (now, evidence_ref.strip()[:200], by, c["id"]))
                self._write(conn, row, "result", f"met: {c['text']}", ctx, refs={"criterion": c["id"], "evidence": evidence_ref.strip()[:200]}, ts=now)
            else:
                conn.execute("update goal_criterion set met_at='', evidence_ref='', met_by='' where id=?", (c["id"],))
                self._write(conn, row, "edit", f"not met any more: {c['text']}", ctx, refs={"criterion": c["id"], "op": "unmet"}, ts=now)
        self._audit(ctx, row, op="criterion_met" if met else "criterion_unmet")
        return dict(conn.execute("select * from goal_criterion where id=?", (c["id"],)).fetchone())

    def blockers_to_done(self, row) -> list[dict]:
        """Evidence criteria still without a reference: they hold a pursued thread back from being resolved `done` unless the user overrides."""
        return [dict(r) for r in self.st.conn.execute(
            "select c.* from goal_criterion c join goal g on g.id=c.goal_id where g.thread_id=? and c.kind='evidence' and (c.met_at='' or c.evidence_ref='') order by c.ord, c.id",
            (row["id"],))]

    # ---- plan steps -----------------------------------------------------------------------------------------------------------
    @staticmethod
    def _step_fields(*, title=None, owner=None, by_date=None) -> dict:
        out = {}
        if title is not None:
            if not title.strip() or len(title.strip()) > 160:
                raise Validation("a step title is 1 to 160 characters")
            out["title"] = title.strip()
        if owner is not None:
            if owner not in STEP_OWNERS:
                raise Validation(f"owner must be one of {STEP_OWNERS}")
            out["owner"] = owner
        if by_date is not None:
            out["by_date"] = _date(by_date, "by_date")
        return out

    @dbcall
    def add_step(self, key, title: str, *, owner: str = "either", by_date: str = "", origin: str = "user", **ctx) -> dict:
        if origin not in STEP_ORIGINS:
            raise Validation(f"origin must be one of {STEP_ORIGINS}")
        f = self._step_fields(title=title, owner=owner, by_date=by_date)
        conn = self.st.conn
        with conn:
            row, goal = self._goal(key)
            n = conn.execute("select count(*) n, coalesce(max(ord),-1) m from plan_step where goal_id=?", (goal["id"],)).fetchone()
            if n["n"] >= MAX_STEPS:
                raise Validation(f"at most {MAX_STEPS} steps")
            now = self.ts.clock()
            sid = conn.execute("insert into plan_step(goal_id,title,owner,by_date,origin,ord,updated_at) values(?,?,?,?,?,?,?)",
                               (goal["id"], f["title"], f["owner"], f["by_date"], origin, n["m"] + 1, now)).lastrowid
            ctx.setdefault("author", "user" if origin == "user" else "kai")
            self._write(conn, row, "edit", f"step added: {f['title']}", ctx, refs={"step": sid, "op": "add", "owner": owner}, ts=now)
        self._audit(ctx, row, op="step_add")
        return dict(conn.execute("select * from plan_step where id=?", (sid,)).fetchone())

    @dbcall
    def update_step(self, key, step_id: int, *, state: str | None = None, title: str | None = None, owner: str | None = None,
                    by_date: str | None = None, run_id: str | None = None, fail: bool = False, **ctx) -> dict:
        """Change a step. Starting or finishing one is a `move`; a failed attempt (`fail`) counts toward "failed twice" and is not a move."""
        if state is not None and state not in STEP_STATES:
            raise Validation(f"state must be one of {STEP_STATES}")
        f = self._step_fields(title=title, owner=owner, by_date=by_date)
        conn = self.st.conn
        with conn:
            row, goal = self._goal(key)
            s = conn.execute("select * from plan_step where id=? and goal_id=?", (int(step_id), goal["id"])).fetchone()
            if s is None:
                raise NotFound(f"step {step_id} not found")
            now = self.ts.clock()
            if state is not None:
                f["state"] = state
            if run_id is not None:
                f["run_id"] = run_id[:60]
            if state == "done":
                f["fails"] = 0
            if fail:
                f["fails"] = s["fails"] + 1
            f = {k: v for k, v in f.items() if v != s[k]}
            if f:
                sets = ", ".join(f"{k}=?" for k in f)
                conn.execute(f"update plan_step set {sets}, updated_at=? where id=?", (*f.values(), now, s["id"]))  # noqa: S608 - fixed column names
                title_now = f.get("title", s["title"])
                if fail:
                    self._write(conn, row, "result", f"step failed: {title_now}", ctx, refs={"step": s["id"], "failed": True, "fails": f["fails"]}, ts=now)
                elif "state" in f and f["state"] in ("running", "done"):
                    self._write(conn, row, "move", f"{title_now}: {s['state']} -> {f['state']}", ctx,
                                refs={"step": s["id"], "from": s["state"], "to": f["state"], "run": f.get("run_id", s["run_id"])}, ts=now)
                else:
                    self._write(conn, row, "edit", f"step changed: {title_now}", ctx, refs={"step": s["id"], "op": "update", "fields": sorted(f)},
                                undo={"step": {k: s[k] for k in f if k in ("state", "title", "owner", "by_date", "run_id")}}, ts=now)
        self._audit(ctx, row, op="step_fail" if fail else "step_update")
        return dict(conn.execute("select * from plan_step where id=?", (s["id"],)).fetchone())

    # ---- asks -----------------------------------------------------------------------------------------------------------------
    @dbcall
    def ask(self, key, question: str, *, options: list[str] | None = None, default: str = "", expires_at: str = "", **ctx) -> dict:
        """Something Kai needs the user to decide. The only thing that makes a pursued thread `needs_you`; may carry a default taken on expiry."""
        question, options = (question or "").strip(), options or []
        if not question or len(question) > 500:
            raise Validation("a question is 1 to 500 characters")
        if not (isinstance(options, list) and all(isinstance(o, str) and o.strip() for o in options)) or len(options) > MAX_OPTIONS:
            raise Validation(f"options are at most {MAX_OPTIONS} short answers")
        if default and options and default not in options:
            raise Validation("the default must be one of the options")
        if expires_at:
            _when(expires_at, "expires_at")
        conn = self.st.conn
        with conn:
            row, goal = self._goal(key)
            now = self.ts.clock()
            aid = conn.execute("insert into goal_ask(goal_id,question,options,default_answer,expires_at,created_at) values(?,?,?,?,?,?)",
                               (goal["id"], question, json.dumps(options, ensure_ascii=False), default, expires_at, now)).lastrowid
            ctx.setdefault("author", "kai")
            self._write(conn, row, "ask", question, ctx, refs={"ask": aid, "options": options, "default": default, "expires_at": expires_at}, ts=now)
        self._audit(ctx, row, op="ask")
        return self._ask_row(aid)

    def _ask_row(self, aid: int) -> dict:
        a = dict(self.st.conn.execute("select * from goal_ask where id=?", (aid,)).fetchone())
        a["options"] = json.loads(a["options"] or "[]")
        return a

    @dbcall
    def answer(self, key, ask_id: int, answer: str, **ctx) -> dict:
        conn = self.st.conn
        with conn:
            row, goal = self._goal(key)
            a = conn.execute("select * from goal_ask where id=? and goal_id=?", (int(ask_id), goal["id"])).fetchone()
            if a is None:
                raise NotFound(f"ask {ask_id} not found")
            if a["state"] != "open":
                raise Validation(f"that question is already {a['state']}")
            options, answer = json.loads(a["options"] or "[]"), (answer or "").strip()
            if not answer or len(answer) > 2000:
                raise Validation("an answer is 1 to 2000 characters")
            if options:
                match = next((o for o in options if o.lower() == answer.lower()), None)
                if match is None:
                    raise Validation(f"the answer must be one of {options}")
                answer = match
            now = self.ts.clock()
            conn.execute("update goal_ask set state='answered', answer=?, answered_at=? where id=?", (answer, now, a["id"]))
            self._write(conn, row, "answer", answer, ctx, refs={"ask": a["id"]}, ts=now)
        self._audit(ctx, row, op="answer")
        return self._ask_row(a["id"])

    @dbcall
    def settle(self, now: str | None = None) -> list[dict]:
        """Close asks whose time is up: take the default when there is one (`defaulted`), else `expired`. -> the asks closed, each with its thread ref."""
        conn = self.st.conn
        now = now or self.ts.clock()
        limit, out = _when(now, "now"), []
        with conn:
            for a in conn.execute("select * from goal_ask where state='open' and expires_at!='' order by id").fetchall():
                if _when(a["expires_at"], "expires_at") > limit:
                    continue
                row = conn.execute("select t.* from thread t join goal g on g.thread_id=t.id where g.id=?", (a["goal_id"],)).fetchone()
                if row is None:
                    continue
                state = "defaulted" if a["default_answer"] else "expired"
                conn.execute("update goal_ask set state=?, answer=?, answered_at=? where id=?", (state, a["default_answer"], now, a["id"]))
                text = f"{a['default_answer']} (default)" if a["default_answer"] else "no answer (expired)"
                self._write(conn, row, "answer", text, {"author": "system", "actor": "system", "via": "system"}, refs={"ask": a["id"], "state": state}, ts=now)
                out.append(self._ask_row(a["id"]) | {"thread": f"T-{row['ref']}"})
        return out

    # ---- health ---------------------------------------------------------------------------------------------------------------
    @dbcall
    def health(self, key, degraded: str = "") -> dict:
        """`needs_you`, `blocked`, `drifting` or `moving` for a pursued, open thread (None for any other). `degraded` names a tool the thread needs
        that is not working (the heartbeat reads that from the registry)."""
        row, goal = self._goal(key, required=False)
        conn, now = self.st.conn, _when(self.ts.clock(), "now")
        moves = [e for e in conn.execute("select kind, ts, refs from thread_entry where thread_id=? and kind in ('move','result','answer','state') order by id desc", (row["id"],)) if _is_move(e)]
        recent = now - datetime.timedelta(days=MOMENTUM_DAYS)
        momentum = sum(1 for e in moves if e["kind"] in ("move", "result") and _when(e["ts"], "ts") >= recent)
        if goal is None or row["stage"] != "pursued" or row["state"] != "open":
            return {"health": None, "reason": "", "momentum": momentum}
        gid, label = goal["id"], f"T-{row['ref']}"
        if conn.execute("select 1 from goal_ask where goal_id=? and state='open'", (gid,)).fetchone():
            return {"health": "needs_you", "reason": "a question is waiting for you", "momentum": momentum}
        failed = conn.execute("select title from plan_step where goal_id=? and fails>=2 and state not in ('done','dropped') order by id", (gid,)).fetchone()
        if failed:
            return {"health": "blocked", "reason": f"'{failed['title']}' failed twice", "momentum": momentum}
        if degraded:
            return {"health": "blocked", "reason": f"{degraded} is not working", "momentum": momentum}
        cap = float(goal["budget_week"])
        ledger = getattr(self.ts, "ledger", None)
        if cap > 0 and ledger is not None and ledger.by_thread(label, 7)["cost_usd"] >= cap:
            return {"health": "blocked", "reason": "the weekly budget is used up", "momentum": momentum}
        days = CADENCE_DAYS.get(goal["cadence"])
        last = _when(moves[0]["ts"], "ts") if moves else _when(row["created_at"], "created_at")
        if days and now - last > datetime.timedelta(days=2 * days):
            return {"health": "drifting", "reason": f"no move for {(now - last).days} days", "momentum": momentum}
        if goal["noop_streak"] >= 3:
            return {"health": "drifting", "reason": f"{goal['noop_streak']} wakes in a row found nothing to do", "momentum": momentum}
        return {"health": "moving", "reason": "", "momentum": momentum}

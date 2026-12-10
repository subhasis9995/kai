"""Routines (A-RT1): "when X happens / every weekday at 8, do Y".

An LLM parses the sentence ONCE into a structured spec; the user reviews it; from then on CODE runs it (scheduler tick or
event bus). Every step goes through the Executor, so policy, taint, reviews and receipts apply exactly as for the
agent. Routines can prepare and draft, but anything that changes the outside world still waits for approval, and
money/credential tools cannot be used in a routine at all."""
from __future__ import annotations

import datetime
import json
import logging
import re
from zoneinfo import ZoneInfo

from .. import aio, prompts
from .. import log as _log
from ..errors import BadOutput, Conflict, NotFound, Validation
from ..policy import Ctx
from ..store import dbcall, ensure_column
from ..taint import TaintTracker
from ..tools_registry import Risk, Untrusted
from ..xcall import xcall

log = logging.getLogger("kai.automation.routines")
SCHEMA = """
create table if not exists routine(
  id integer primary key autoincrement, name text not null, status text not null default 'draft', trigger text not null,
  steps text not null, summary text not null default '', source_text text not null default '', created text not null,
  last_run text, last_day text, last_status text not null default '', run_count integer not null default 0);
create table if not exists routine_run(
  id integer primary key autoincrement, routine_id integer not null, ts text not null, status text not null,
  log text not null default '[]', event_key text unique);
create index if not exists routine_run_routine on routine_run(routine_id);
"""
MAX_STEPS = 6
EVENTS = ("mail.arrived", "watch.fired", "calendar.soon", "file.changed")
MONTHLY_DAY_MAX = 28    # capped below 29 on purpose: day 29-31 does not exist in every month (Feb, Apr, ...)
INTERVAL_MIN_MINUTES = 15   # C-U6's own "floor 15" - never fire an interval trigger more often than this
TEMPLATE = re.compile(r"\{\{\s*([\w.]+)\s*\}\}")
FORBIDDEN = (Risk.FINANCIAL, Risk.CREDENTIAL)


def _now():
    return datetime.datetime.now(datetime.UTC)


def _hhmm(s):
    m = re.match(r"^([01]?\d|2[0-3]):([0-5]\d)$", str(s or ""))
    if not m:
        raise Validation("time must look like 08:00")
    return int(m.group(1)) * 60 + int(m.group(2))


def render(value, scope: dict):
    """{{event.subject}}, {{today}}, {{saved_name}}. Unknown names render as empty text (never raise into a run)."""
    if isinstance(value, str):
        def sub(m):
            cur = scope
            for part in m.group(1).split("."):
                cur = cur.get(part, "") if isinstance(cur, dict) else ""
            return str(cur)[:4000]
        return TEMPLATE.sub(sub, value)
    if isinstance(value, dict):
        return {k: render(v, scope) for k, v in value.items()}
    if isinstance(value, list):
        return [render(v, scope) for v in value]
    return value


def validate_spec(spec: dict, registry) -> dict:
    """Raise Validation with a plain-words reason; return the cleaned spec."""
    if not isinstance(spec, dict):
        raise Validation("the routine is not an object")
    name = str(spec.get("name", "")).strip()[:80]
    if not name:
        raise Validation("a routine needs a name")
    trig = spec.get("trigger") or {}
    if trig.get("type") == "daily":
        _hhmm(trig.get("at"))
        wd = trig.get("weekdays")
        if wd is not None and (not isinstance(wd, list) or any(not isinstance(d, int) or not 0 <= d <= 6 for d in wd)):
            raise Validation("weekdays must be numbers 0 (Monday) to 6 (Sunday)")
        trig = {"type": "daily", "at": trig["at"], **({"weekdays": sorted(set(wd))} if wd else {})}
    elif trig.get("type") == "weekly":
        # C-U6: "weekly (weekdays plus time)" is exactly what daily+weekdays already does above - the only
        # real difference is that weekdays is MANDATORY here (that is what makes it "weekly" rather than
        # "every day"). Kept as its own type string (the spec lists 5 distinct types, and a caller/LLM
        # composing a spec by name should be able to say "weekly" without knowing daily's optional-weekdays
        # trick), but tick() below dispatches daily and weekly through the same matching branch since the
        # stored shape and once-per-day catch-up semantics are identical.
        _hhmm(trig.get("at"))
        wd = trig.get("weekdays")
        if not isinstance(wd, list) or not wd or any(not isinstance(d, int) or not 0 <= d <= 6 for d in wd):
            raise Validation("weekly needs weekdays: a non-empty list of numbers 0 (Monday) to 6 (Sunday)")
        trig = {"type": "weekly", "at": trig["at"], "weekdays": sorted(set(wd))}
    elif trig.get("type") == "monthly":
        _hhmm(trig.get("at"))
        day = trig.get("day")
        if not isinstance(day, int) or not 1 <= day <= MONTHLY_DAY_MAX:
            raise Validation(f"day must be a number from 1 to {MONTHLY_DAY_MAX}",
                              "Capped at 28 so the trigger fires reliably every month, including February")
        trig = {"type": "monthly", "at": trig["at"], "day": day}
    elif trig.get("type") == "interval":
        minutes = trig.get("minutes")
        if not isinstance(minutes, int) or minutes < INTERVAL_MIN_MINUTES:
            raise Validation(f"interval must be at least {INTERVAL_MIN_MINUTES} minutes")
        trig = {"type": "interval", "minutes": minutes}
    elif trig.get("type") == "event":
        if trig.get("event") not in EVENTS:
            raise Validation(f"event must be one of {EVENTS}")
        trig = {"type": "event", "event": trig["event"], "match": {k: str(v)[:100] for k, v in (trig.get("match") or {}).items() if k == "contains"}}
    else:
        raise Validation("the trigger must be daily, weekly, monthly, interval or event")
    steps = spec.get("steps")
    if not isinstance(steps, list) or not steps:
        raise Validation("a routine needs at least one step")
    if len(steps) > MAX_STEPS:
        raise Validation(f"at most {MAX_STEPS} steps")
    clean, saved = [], set()
    for i, s in enumerate(steps, 1):
        tool = registry.get(str(s.get("tool", ""))) if registry.has(str(s.get("tool", ""))) else None
        if tool is None:
            raise Validation(f"step {i}: unknown tool {s.get('tool')!r}")
        if tool.risk in FORBIDDEN:
            raise Validation(f"step {i}: {tool.name} moves money or uses credentials and cannot run in a routine")
        args = s.get("args") or {}
        props = set(tool.params.model_json_schema().get("properties", {}))
        extra = [k for k in args if k not in props]
        if extra:
            raise Validation(f"step {i}: {tool.name} has no parameter {extra[0]!r}", f"Parameters: {sorted(props)}")
        sa = s.get("save_as")
        if sa is not None and not re.match(r"^[a-z][a-z0-9_]{0,20}$", str(sa)):
            raise Validation(f"step {i}: save_as must be a short lowercase name")
        for ref in TEMPLATE.findall(json.dumps(args)):
            root = ref.split(".")[0]
            if root not in ("event", "today") and root not in saved:
                raise Validation(f"step {i}: {{{{{ref}}}}} is not available yet", "Use event data, today, or a name saved by an earlier step")
        if sa:
            saved.add(sa)
        clean.append({"tool": tool.name, "args": args, "save_as": sa} if sa else {"tool": tool.name, "args": args})
    return {"name": name, "trigger": trig, "steps": clean, "summary": str(spec.get("summary", ""))[:300]}


def describe_risk(spec: dict, registry) -> list[dict]:
    """For the review screen: what each step may do and whether it asks first."""
    out = []
    for s in spec["steps"]:
        t = registry.get(s["tool"])
        out.append({"tool": t.name, "risk": t.risk.name, "asks_first": t.risk >= Risk.WRITE_EXTERNAL})
    return out


class Routines:
    def __init__(self, store, registry, executor, bus=None, inbox=None, profile_tz=lambda: "UTC", audit=None, clock=_now, autonomy=lambda: "ask_external"):
        self.st, self.reg, self.ex, self.bus, self.inbox = store, registry, executor, bus, inbox
        self.tz, self.audit, self.clock, self.autonomy = profile_tz, audit, clock, autonomy
        store.conn.executescript(SCHEMA)
        # PC-21 (C-R3): a run that stops at `awaiting_review` needs to remember where it stopped so
        # `resume()` can continue the remaining steps with the same scope and taint state.
        ensure_column(store.conn, "routine_run", "review_id", "text")
        ensure_column(store.conn, "routine_run", "step_index", "integer not null default 0")
        ensure_column(store.conn, "routine_run", "scope_json", "text not null default '{}'")
        ensure_column(store.conn, "routine_run", "tainted", "integer not null default 0")
        ensure_column(store.conn, "routine_run", "taint_sources", "text not null default '[]'")
        # PC-41 (C-U6): `last_day` (a DATE) is fine for daily/weekly/monthly, which each fire at most once
        # per calendar day - but `interval` can fire several times within the same day, so it needs its own
        # full timestamp to measure elapsed real time against.
        ensure_column(store.conn, "routine", "last_fired_at", "text")
        self.on_finished = None   # PO-50: fn(routine, status, log) after every run - the brain records it as a journey
        if bus is not None:
            for ev in EVENTS:
                bus.subscribe(ev, "routines", self._on_event)

    # ---- create (LLM parses once)
    async def parse(self, text: str, ask) -> dict:
        """Ask the model once (`ask(prompt)`: sync callables run off-loop) and store the reviewed-later draft."""
        tools = "\n".join(f"- {t.name} [{t.risk.name}] {json.dumps(list(t.params.model_json_schema().get('properties', {})))}"
                          for t in self.reg.list() if t.risk not in FORBIDDEN and not t.name.startswith("browser_") and t.name != "request_user")
        raw = await xcall(ask, "step", prompts.get("routine_parse", today=datetime.date.today().isoformat(), text=text[:1500], tools=tools))
        m = re.search(r"\{.*\}", raw or "", re.S)
        if not m:
            raise BadOutput("could not turn that into a routine", "Try describing it again with a time or an event")
        try:
            spec = json.loads(m.group(0))
        except ValueError as e:
            raise BadOutput("the routine was not valid JSON") from e
        return self.create(spec, text)

    @dbcall
    def create(self, spec: dict, source_text: str = "") -> dict:
        spec = validate_spec(spec, self.reg)
        with self.st.conn:
            cur = self.st.conn.execute("insert into routine(name,status,trigger,steps,summary,source_text,created) values(?,?,?,?,?,?,?)",
                                       (spec["name"], "draft", json.dumps(spec["trigger"]), json.dumps(spec["steps"]), spec["summary"],
                                        source_text[:1500], self.clock().isoformat()))
        if self.audit:
            self.audit.record("user", "routine.create", spec["name"][:40], meta={"steps": len(spec["steps"])})
        return self.get(cur.lastrowid)

    @dbcall
    def get(self, rid: int) -> dict:
        r = self.st.conn.execute("select * from routine where id=?", (rid,)).fetchone()
        if r is None:
            raise NotFound(f"routine {rid} not found")
        d = dict(r)
        d["trigger"], d["steps"] = json.loads(d["trigger"]), json.loads(d["steps"])
        d["risks"] = describe_risk(d, self.reg) if all(self.reg.has(s["tool"]) for s in d["steps"]) else []
        return d

    @dbcall
    def list(self) -> list[dict]:
        return [self.get(r["id"]) for r in self.st.conn.execute("select id from routine order by id desc")]

    @dbcall
    def set_status(self, rid: int, status: str) -> dict:
        if status not in ("draft", "active", "paused"):
            raise Validation("status must be draft, active or paused")
        r = self.get(rid)
        if status == "active":
            validate_spec({"name": r["name"], "trigger": r["trigger"], "steps": r["steps"]}, self.reg)   # tools may have changed since
        with self.st.conn:
            self.st.conn.execute("update routine set status=? where id=?", (status, rid))
        if self.audit:
            self.audit.record("user", "routine.status", r["name"][:40], meta={"status": status})
        return self.get(rid)

    @dbcall
    def delete(self, rid: int):
        self.get(rid)
        with self.st.conn:
            self.st.conn.execute("delete from routine_run where routine_id=?", (rid,))
            self.st.conn.execute("delete from routine where id=?", (rid,))

    @dbcall
    def runs(self, rid: int, limit=20) -> list[dict]:
        self.get(rid)
        out = []
        for r in self.st.conn.execute("select * from routine_run where routine_id=? order by id desc limit ?", (rid, limit)):
            d = dict(r)
            d["log"] = json.loads(d["log"])
            out.append(d)
        return out

    @dbcall
    def get_run(self, run_id: int) -> dict:
        r = self.st.conn.execute("select * from routine_run where id=?", (run_id,)).fetchone()
        if r is None:
            raise NotFound(f"routine run {run_id} not found")
        d = dict(r)
        d["log"] = json.loads(d["log"])
        d["taint_sources"] = json.loads(d.get("taint_sources") or "[]")
        return d

    # ---- triggers
    async def tick(self) -> list[int]:
        """Daily/weekly/monthly/interval triggers due now (once per period; called every minute by the
        janitor - see automation/service.py). "Once per period, catch-up allowed later the same period":
        if a tick is late (process asleep/restarted, missed the exact minute), the next tick that notices
        we're past the trigger time and haven't fired for this period yet still fires it exactly once.
        `event` triggers are handled separately by `_on_event`, not here."""
        now_utc = self.clock()
        try:
            local = now_utc.astimezone(ZoneInfo(self.tz()))
        except Exception:  # noqa: BLE001 - bad timezone: UTC
            local = now_utc
        today, mins = local.date().isoformat(), local.hour * 60 + local.minute
        ran = []
        for r in await aio.run_blocking(self.list):
            t = r["trigger"]
            ttype = t["type"]
            if r["status"] != "active" or ttype not in ("daily", "weekly", "monthly", "interval"):
                continue
            if ttype in ("daily", "weekly"):
                # weekly is daily+mandatory-weekdays under the hood (see validate_spec) - same once-per-day
                # catch-up column (last_day) and matching shape, just always weekday-filtered for weekly.
                if r["last_day"] == today:
                    continue
                wd = t["weekdays"] if ttype == "weekly" else t.get("weekdays")
                if wd and local.weekday() not in wd:
                    continue
                if mins < _hhmm(t["at"]):
                    continue
            elif ttype == "monthly":
                # once per calendar month: compare the stored last_day's "YYYY-MM" prefix, not full equality
                # (a plain daily-style check would never re-fire in month N+1 either - this re-arms it).
                if (r["last_day"] or "")[:7] == today[:7]:
                    continue
                if local.day != t["day"] or mins < _hhmm(t["at"]):
                    continue
            else:   # interval: elapsed real time since last fire, not a calendar period at all
                last = r.get("last_fired_at")
                if last and (now_utc - datetime.datetime.fromisoformat(last)).total_seconds() < t["minutes"] * 60:
                    continue
            key = f"routine:{r['id']}:{now_utc.isoformat()}" if ttype == "interval" else f"routine:{r['id']}:{today}"
            await self.run(r["id"], key=key)
            if ttype == "interval":
                await self.st.atx(lambda c, r=r: c.execute("update routine set last_fired_at=? where id=?", (now_utc.isoformat(), r["id"])))
            else:
                await self.st.atx(lambda c, r=r: c.execute("update routine set last_day=? where id=?", (today, r["id"])))
            ran.append(r["id"])
        return ran

    async def _on_event(self, ev: dict):
        for r in await aio.run_blocking(self.list):
            t = r["trigger"]
            if r["status"] != "active" or t["type"] != "event" or t["event"] != ev["type"]:
                continue
            needle = (t.get("match") or {}).get("contains", "").lower()
            if needle and needle not in json.dumps(ev["payload"], default=str).lower():
                continue
            try:
                await self.run(r["id"], event=ev["payload"], key=f"routine:{r['id']}:{ev['key']}")
            except Conflict:
                continue        # at-least-once delivery: this event already ran this routine

    # ---- run
    async def _run_steps(self, steps: list[dict], ctx: Ctx, tracker: TaintTracker, scope: dict, log_: list[dict],
                          start_index: int) -> tuple[str, int]:
        """Run `steps[start_index:]` (0-based) through the Executor, mutating `scope`/`log_` in place.
        Shared by `run()` (start_index=0) and `resume()` (start_index=the saved step_index) so the
        step-by-step semantics (save_as, stop-on-review, stop-on-failure) live in exactly one place.
        Returns (status, step_index): step_index is the 1-based index of the step that stopped the loop
        (review/failed), or len(steps) once every step has run ("done")."""
        status, step_index = "done", len(steps)
        for i, step in enumerate(steps[start_index:], start_index + 1):
            args = render(step["args"], scope)
            res = await xcall(self.ex.execute, step["tool"], args, ctx, tracker)
            log_.append({"step": i, "tool": step["tool"], "status": res.status, "detail": (res.reason or "")[:120], "review_id": res.review_id})
            if res.status == "ok":
                if step.get("save_as"):
                    v = res.value
                    scope[step["save_as"]] = v.text if isinstance(v, Untrusted) else str(v)
            elif res.status == "review":
                status, step_index = "awaiting_review", i
                break                              # later steps may depend on this one: wait for the user
            else:
                status, step_index = "failed", i
                break
        return status, step_index

    async def _finish(self, r: dict, run_id: int, rid: int, status: str, step_index: int, log_: list[dict],
                       scope: dict, tracker: TaintTracker, now, *, bump_count: bool) -> None:
        """Persist a run's terminal (or awaiting-review) state and notify. `bump_count` is True only for the
        initial `run()` call: a `resume()` continuing the SAME run must not double-count `routine.run_count`,
        which was already incremented when this run first stopped at `awaiting_review`."""
        review_id = log_[-1]["review_id"] if status == "awaiting_review" and log_ else None

        def _tx(c):
            c.execute("update routine_run set status=?, log=?, step_index=?, scope_json=?, tainted=?, taint_sources=?, "
                      "review_id=? where id=?",
                      (status, json.dumps(log_), step_index, json.dumps(scope), int(tracker.tainted),
                       json.dumps(tracker.sources), review_id, run_id))
            if bump_count:
                c.execute("update routine set last_run=?, last_status=?, run_count=run_count+1 where id=?", (now.isoformat(), status, rid))
            else:
                c.execute("update routine set last_status=? where id=?", (status, rid))
        await self.st.atx(_tx)
        if self.on_finished is not None:
            await aio.run_blocking(self.on_finished, r, status, log_)
        if self.audit:
            self.audit.record("system", "routine.run", r["name"][:40], "ok" if status == "done" else "skipped", meta={"status": status})
        if self.inbox and status == "awaiting_review":   # a routine waiting on an approval is something the person has to act on
            await aio.run_blocking(self.inbox.add, "needs_you", f"Routine “{r['name']}” is waiting for your approval", link="/routines",
                                   dedupe=f"routine-run:{run_id}:{status}")
        elif self.inbox:
            title = f"Routine “{r['name']}” {'ran' if status == 'done' else 'stopped: ' + (log_[-1]['detail'] or log_[-1]['status'])}"
            await aio.run_blocking(self.inbox.add, "routine", title, link="/routines", dedupe=f"routine-run:{run_id}:{status}")

    async def run(self, rid: int, event: dict | None = None, key: str | None = None) -> dict:
        """Run every step through the Executor (sync executors run off-loop). Cancellation leaves the run row 'running'."""
        r = await aio.run_blocking(self.get, rid)
        now = self.clock()
        try:
            cur = await self.st.atx(lambda c: c.execute("insert into routine_run(routine_id,ts,status,event_key) values(?,?,?,?)",
                                                        (rid, now.isoformat(), "running", key)))
        except Exception:  # noqa: BLE001 - unique event_key: this trigger already ran (at-least-once delivery)
            raise Conflict("this trigger already ran") from None
        run_id = cur.lastrowid
        tracker = TaintTracker()
        if event:               # event content (a mail subject, a page title) comes from outside: the run starts tainted
            tracker.mark(Untrusted("event", json.dumps(event, default=str)[:4000]))
        # actor=routine: money/credentials are denied; external writes become reviews the user answers later
        ctx = Ctx(actor="routine", interactive=True, autonomy=self.autonomy(), user_text=r["source_text"] or r["name"])
        scope = {"event": event or {}, "today": now.date().isoformat()}
        log_: list[dict] = []
        token = _log.set_turn(f"run-routine-{run_id}")   # AG-11: the run's model calls carry its id in the usage ledger
        try:
            status, step_index = await self._run_steps(r["steps"], ctx, tracker, scope, log_, 0)
            await self._finish(r, run_id, rid, status, step_index, log_, scope, tracker, now, bump_count=True)
        finally:
            _log.reset_turn(token)
        return {"run_id": run_id, "status": status, "log": log_}

    async def resume(self, rid: int, run_id: int) -> dict:
        """Continue a routine run that stopped at `awaiting_review` once its review has been decided
        (C-R3). Called directly (API) or automatically via `resume_if_pending` when the review is approved."""
        run = await aio.run_blocking(self.get_run, run_id)
        if run["routine_id"] != rid:
            raise NotFound(f"routine run {run_id} not found for routine {rid}")
        if run["status"] != "awaiting_review":
            raise Conflict(f"run is {run['status']}", "Only a run awaiting review can be resumed")
        rv_status = "executed"
        if run["review_id"]:
            rv_status = (await xcall(self.ex.reviews.get, run["review_id"]))["status"]
        if rv_status == "pending":
            raise Conflict("the review is still waiting for your decision", "Approve or reject it first")
        r = await aio.run_blocking(self.get, rid)
        now = self.clock()
        log_ = list(run["log"])
        scope = json.loads(run["scope_json"])
        tracker = TaintTracker()
        tracker.tainted = bool(run["tainted"])
        tracker.sources = list(run["taint_sources"])
        if rv_status != "executed":
            # rejected/expired/superseded/failed/uncertain: the reviewed step did not run cleanly. A routine
            # is a fixed, deterministic list of steps (unlike a browser loop, which re-derives its next move
            # from an LLM) - there is nothing safe to keep going with, so the run stops here as "failed".
            status, step_index = "failed", run["step_index"]
        else:
            # KNOWN LIMITATION (documented per PC-21): the reviewed step already ran for real via
            # `Executor.resolve`'s approve path (executor.py `resolve()` -> `_run()`) BEFORE this resume was
            # ever called - decoupled from this routine's own loop. Its actual return value is therefore not
            # recoverable here: `Reviews.finish()` only stores a short outcome string ("ok"/"handler raised"),
            # never the tool's real result, and reconstructing it from `Receipts`' scrubbed summary would be
            # lossy and easy to get subtly wrong. So if the reviewed step had `save_as`, its scope value is
            # deliberately left unset here rather than guessed at - routines can never reach FINANCIAL/
            # CREDENTIAL tools (FORBIDDEN, above) so nothing high-stakes depends on this value, and any later
            # step that templates `{{that_name}}` renders it as empty text (render()'s existing "unknown
            # names render as empty text" behavior) instead of crashing the run.
            ctx = Ctx(actor="routine", interactive=True, autonomy=self.autonomy(), user_text=r["source_text"] or r["name"])
            status, step_index = await self._run_steps(r["steps"], ctx, tracker, scope, log_, run["step_index"])
        await self._finish(r, run_id, rid, status, step_index, log_, scope, tracker, now, bump_count=False)
        return {"run_id": run_id, "status": status, "log": log_}

    async def resume_if_pending(self, review_id: str) -> None:
        """Best-effort: if a routine run is sitting at `awaiting_review` for this exact review, continue it.
        Wired as the reviews API's `on_approved` hook so approving a review in the Reviews screen also
        resumes the routine that was waiting on it, with no extra click."""
        row = await self.st.atx(lambda c: c.execute(
            "select id, routine_id from routine_run where review_id=? and status='awaiting_review' order by id desc limit 1",
            (review_id,)).fetchone())
        if row is None:
            return
        try:
            await self.resume(row["routine_id"], row["id"])
        except (Conflict, NotFound):
            pass

"""Usage ledger + budgets (A-U). Every model call, local or external, is one row; caps apply to external only."""
import datetime

from . import log as _log
from .errors import BudgetStop
from .store import dbcall, ensure_column

SCHEMA = """
create table if not exists usage(
  id integer primary key autoincrement, ts text not null, day text not null, provider text not null,
  model text not null default '', role text not null default '', feature text not null default '',
  external integer not null default 0, in_tokens integer not null default 0, out_tokens integer not null default 0,
  cost_usd real not null default 0, ms integer, ref text, estimated integer not null default 0, ok integer not null default 1);
create index if not exists usage_day on usage(day);
"""


async def job_meta(ledger, ref: str) -> dict:
    """Chat-message meta for a message a background job posts: that job's tokens so far, local vs Claude (the bubble shows `local N · Claude N`)."""
    if ledger is None or not ref:
        return {}
    try:
        from . import aio  # noqa: PLC0415

        u = (await aio.run_blocking(ledger.by_ref, [ref]))[str(ref)[:60]]
    except Exception:  # noqa: BLE001 - a token tally never blocks a result
        return {}
    return {"local_tokens": u["local_tokens"], "ext_tokens": u["ext_tokens"], "tokens": {"local": u["local"], "claude": u["claude"]}}


def _zero() -> dict:
    side = lambda: {"in": 0, "out": 0, "total": 0, "calls": 0, "cost_usd": 0.0}  # noqa: E731
    return {"local": side(), "claude": side(), "local_tokens": 0, "ext_tokens": 0}


class Ledger:
    def __init__(self, store, today=datetime.date.today):
        self.st, self._today = store, today
        store.conn.executescript(SCHEMA)
        ensure_column(store.conn, "usage", "cid", "text")   # AG-11: the chat turn / run the call belonged to
        ensure_column(store.conn, "usage", "thread", "text")   # PTR-13: the thread (`T-12`) the call was made for
        with store.conn:
            store.conn.execute("create index if not exists usage_cid on usage(cid)")
            store.conn.execute("create index if not exists usage_thread on usage(thread)")

    @dbcall
    def record(self, provider, model, role, in_tokens=0, out_tokens=0, *, external=False, cost_usd=0.0, ms=None,
               ref="", feature="", estimated=False, ok=True, cid=None, thread=None):
        """`cid` (AG-11): the turn/run id; the gateway reads it on the event loop and passes it, because this may run on a
        worker thread where the context variable is not set. None = read it here (direct callers on the loop).
        `thread` (PTR-13): the thread ref the work is for; None = the context's current thread."""
        cid = _log.get_turn() if cid is None else cid
        thread = _log.get_thread() if thread is None else thread
        with self.st.conn:
            self.st.conn.execute(
                "insert into usage(ts,day,provider,model,role,feature,external,in_tokens,out_tokens,cost_usd,ms,ref,estimated,ok,cid,thread)"
                " values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (datetime.datetime.now(datetime.UTC).isoformat(), self._today().isoformat(), provider, model,
                 role, feature, int(external), int(in_tokens), int(out_tokens), float(cost_usd or 0),
                 None if ms is None else int(ms), str(ref)[:60], int(estimated), int(ok), (str(cid)[:60] or None),
                 (str(thread)[:20] or None)))

    @dbcall
    def by_thread(self, thread: str, days: int | None = None) -> dict:
        """What the work for one thread cost: external and local tokens, cost and calls; `days` limits it to the last N days."""
        sql, args = "thread=?", [str(thread)[:20]]
        if days:
            sql += " and day>=?"
            args.append((self._today() - datetime.timedelta(days=int(days) - 1)).isoformat())
        a = self._agg(sql, args)
        return {"ref": str(thread)[:20], "ext_tokens": a["external_tokens"], "local_tokens": a["local_tokens"], "cost_usd": round(a["cost_usd"], 6), "calls": a["calls"]}

    def mark(self) -> int:
        """Id of the newest usage row; pass to `since` to total what was spent after this point (one chat turn)."""
        return self.st.conn.execute("select coalesce(max(id),0) m from usage").fetchone()["m"]

    def since(self, mark: int | str) -> dict:
        """Tokens of one unit of work. A string is a turn/run id (AG-11: only that turn's calls, never a concurrent
        background job's); an int is the old id watermark (everything recorded after it)."""
        where, arg = ("cid=?", mark) if isinstance(mark, str) else ("id>?", mark)
        r = self.st.conn.execute(
            "select coalesce(sum(case when external=1 then in_tokens+out_tokens end),0) e,"
            " coalesce(sum(case when external=0 then in_tokens+out_tokens end),0) l from usage where " + where, (arg,)).fetchone()
        return {"ext_tokens": r["e"], "local_tokens": r["l"]}

    @dbcall
    def cost_of(self, cid: str) -> dict:
        """AG-11: what one turn/run spent - external tokens, local tokens, cost and the highest tier it reached."""
        if not cid:
            return {"ext_tokens": 0, "local_tokens": 0, "cost_usd": 0.0, "tier": ""}
        r = self.st.conn.execute(
            "select coalesce(sum(case when external=1 then in_tokens+out_tokens end),0) e,"
            " coalesce(sum(case when external=0 then in_tokens+out_tokens end),0) l, coalesce(sum(cost_usd),0) c,"
            " max(case when provider='gemini' then 2 when external=1 then 1 else 0 end) t, count(*) n from usage where cid=?",
            (str(cid)[:60],)).fetchone()
        tier = "" if not r["n"] else ("local", "claude", "gemini")[int(r["t"] or 0)]
        return {"ext_tokens": r["e"], "local_tokens": r["l"], "cost_usd": round(float(r["c"] or 0), 6), "tier": tier}

    def _agg(self, where, args):
        r = self.st.conn.execute(
            "select coalesce(sum(case when external=1 then in_tokens+out_tokens end),0) e,"
            " coalesce(sum(case when external=0 then in_tokens+out_tokens end),0) l,"
            " coalesce(sum(cost_usd),0) c, count(*) n from usage where " + where, args).fetchone()
        return {"external_tokens": r["e"], "local_tokens": r["l"], "cost_usd": r["c"], "calls": r["n"]}

    @dbcall
    def by_ref(self, refs: list[str]) -> dict[str, dict]:
        """Tokens per job: for each ref (a report / course / post / task id) the local and Claude (external) input, output, calls and cost
        recorded in the ledger. Refs with no calls are returned as zeros, so a caller can show `local 0 / Claude 0` honestly."""
        refs = [str(r)[:60] for r in dict.fromkeys(refs) if r]
        out = {r: _zero() for r in refs}
        if not refs:
            return out
        ph = ",".join("?" for _ in refs)
        rows = self.st.conn.execute(
            f"select ref, external, sum(in_tokens) i, sum(out_tokens) o, count(*) n, sum(cost_usd) c from usage where ref in ({ph}) group by ref, external",  # noqa: S608 - placeholders only
            refs).fetchall()
        for r in rows:
            side = out[r["ref"]]["claude" if r["external"] else "local"]
            side.update({"in": r["i"], "out": r["o"], "total": r["i"] + r["o"], "calls": r["n"], "cost_usd": round(r["c"] or 0.0, 6)})
        for v in out.values():
            v["local_tokens"], v["ext_tokens"] = v["local"]["total"], v["claude"]["total"]
        return out

    def summary(self) -> dict:
        d = self._today()
        return {"today": self._agg("day=?", (d.isoformat(),)),
                "month": self._agg("day like ?", (d.strftime("%Y-%m") + "-%",))}

    @dbcall
    def by_day(self, days=30) -> list[dict]:
        since = (self._today() - datetime.timedelta(days=days - 1)).isoformat()
        rows = self.st.conn.execute(
            "select day, sum(case when external=1 then in_tokens+out_tokens else 0 end) e,"
            " sum(case when external=0 then in_tokens+out_tokens else 0 end) l, sum(cost_usd) c, count(*) n"
            " from usage where day>=? group by day order by day desc", (since,)).fetchall()
        return [{"day": r["day"], "external_tokens": r["e"], "local_tokens": r["l"], "cost_usd": r["c"], "calls": r["n"]}
                for r in rows]

    @dbcall
    def by_feature(self, days=30) -> list[dict]:
        since = (self._today() - datetime.timedelta(days=days - 1)).isoformat()
        rows = self.st.conn.execute(
            "select feature, provider, external, sum(in_tokens+out_tokens) t, count(*) n from usage where day>=?"
            " group by feature, provider, external order by t desc", (since,)).fetchall()
        return [{"feature": r["feature"], "provider": r["provider"], "external": bool(r["external"]),
                 "tokens": r["t"], "calls": r["n"]} for r in rows]


class Budgets:
    """Daily/monthly caps on EXTERNAL tokens. 0 = unlimited. warn >= 80%, stop >= 100%."""

    def __init__(self, store, ledger):
        self.st, self.ledger = store, ledger

    @dbcall
    def set(self, daily=None, monthly=None):
        for k, v in (("budget.daily", daily), ("budget.monthly", monthly)):
            if v is not None:
                if int(v) < 0:
                    raise ValueError("cap must be >= 0")
                self.st.set_setting(k, int(v))

    @dbcall
    def caps(self):
        return self.st.get_setting("budget.daily", 0), self.st.get_setting("budget.monthly", 0)

    @dbcall
    def status(self) -> dict:
        s, (dc, mc) = self.ledger.summary(), self.caps()
        du, mu = s["today"]["external_tokens"], s["month"]["external_tokens"]
        dp = round(100 * du / dc) if dc else 0
        mp = round(100 * mu / mc) if mc else 0
        worst = max(dp, mp)
        level = "stop" if worst >= 100 else "warn" if worst >= 80 else "ok"
        return {"daily_used": du, "daily_cap": dc, "daily_pct": dp, "monthly_used": mu, "monthly_cap": mc,
                "monthly_pct": mp, "level": level, "local_today": s["today"]["local_tokens"],
                "cost_today": s["today"]["cost_usd"], "cost_month": s["month"]["cost_usd"]}

    @dbcall
    def check(self):
        st = self.status()
        if st["level"] == "stop":
            which = "daily" if st["daily_pct"] >= 100 else "monthly"
            raise BudgetStop(f"External {which} token cap reached.",
                             hint="Raise the cap in Settings > Usage, or wait for the next period.")

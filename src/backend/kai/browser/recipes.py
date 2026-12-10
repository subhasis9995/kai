"""Record a browser run as a reusable recipe and replay it deterministically (A-BR10).

Refs (e12) change between page loads, so steps are stored by target = role + accessible name. Replay resolves each
target on a fresh snapshot, runs the step through the Executor (policy and reviews still apply), and reports `drift`
when the page no longer matches, so the caller can fall back to the agent."""
from __future__ import annotations

import datetime
import json
import re
from dataclasses import dataclass, field

from .. import aio
from ..errors import NotFound, Validation
from ..policy import Ctx
from ..store import dbcall
from ..taint import TaintTracker
from .agent import acall
from .snapshot import match_target

REPLAYABLE = {"browser_open", "browser_click", "browser_type", "browser_select", "browser_press", "browser_wait",
              "browser_scroll", "browser_hover", "browser_back", "browser_forward", "browser_reload", "browser_tab_new",
              "browser_tab_switch", "browser_tab_close"}   # tab ids (t1, t2..) replay in the order the tabs were opened
NEEDS_TARGET = {"browser_click", "browser_type", "browser_select", "browser_hover"}
_SELECTOR = re.compile(r'^\s*([\w-]+)(?:\s+"(.*)")?\s*$')
SCHEMA = """
create table if not exists recipe(
  name text not null, version integer not null, created text not null, description text not null default '',
  params text not null default '[]', steps text not null, source_run text, primary key(name, version));
"""
NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
PLACEHOLDER = re.compile(r"\{(\w+)\}")


def selector_of(target: dict) -> str:
    """`tree`-mode notation of an element: role "accessible name" (the same text a tree snapshot shows)."""
    return f'{target["role"]} "{target.get("name", "")}"'


def parse_selector(sel: str) -> dict:
    m = _SELECTOR.match(sel or "")
    if not m:
        raise Validation(f"bad selector {sel!r}", 'Use the tree form: role "accessible name"')
    return {"role": m.group(1), "name": m.group(2) or ""}


def build_recipe(trace: list[dict], params: dict[str, str] | None = None) -> list[dict]:
    """trace rows: {tool, args, target?, status}. Only successful replayable steps are kept.
    Any literal equal to a parameter VALUE becomes {name} so the recipe can be re-run with new values."""
    params = {k: v for k, v in (params or {}).items() if v}
    steps = []
    for row in trace:
        if row.get("tool") not in REPLAYABLE or row.get("status") not in ("ok",):
            continue
        args = dict(row.get("args") or {})
        args.pop("session_id", None)
        args.pop("ref", None)
        for k, v in list(args.items()):
            if isinstance(v, str):
                for pname, pval in params.items():
                    if v == pval:
                        args[k] = "{" + pname + "}"
        step = {"tool": row["tool"], "args": args}
        if row["tool"] in NEEDS_TARGET:
            t = row.get("target") or {}
            if not t.get("role"):
                raise Validation("a step has no recorded target", "Record the run again")
            step["target"] = {"role": t["role"], "name": t.get("name", ""), "selector": selector_of(t)}
        steps.append(step)
    if not steps:
        raise Validation("nothing to record", "The run had no replayable steps")
    return steps


def fill(value, params: dict):
    if isinstance(value, str):
        def sub(m):
            if m.group(1) not in params:
                raise Validation(f"missing parameter: {m.group(1)}")
            return str(params[m.group(1)])
        return PLACEHOLDER.sub(sub, value)
    return value


def find_target(elements: list[dict], target: dict) -> dict | None:
    exact, _ = match_target(elements, target)   # the shared strict matcher first (PB-11); recipes keep their drift tolerance below
    if exact is not None:
        return exact
    role, name = target["role"], (target.get("name") or "").strip()
    same = [e for e in elements if e["role"] == role]
    for pred in (lambda e: e["name"] == name, lambda e: e["name"].lower() == name.lower(),
                 lambda e: name and (name.lower() in e["name"].lower() or e["name"].lower() in name.lower())):
        hit = [e for e in same if pred(e)]
        if hit:
            return hit[0]
    return None


class Recipes:
    def __init__(self, store, audit=None):
        self.st, self.audit = store, audit
        store.conn.executescript(SCHEMA)

    @dbcall
    def save(self, name, steps, params=(), description="", source_run=None) -> dict:
        if not NAME.match(name or ""):
            raise Validation("recipe name must be lowercase letters, digits, - or _")
        v = (self.st.conn.execute("select max(version) v from recipe where name=?", (name,)).fetchone()["v"] or 0) + 1
        with self.st.conn:
            self.st.conn.execute(
                "insert into recipe(name,version,created,description,params,steps,source_run) values(?,?,?,?,?,?,?)",
                (name, v, datetime.datetime.now(datetime.UTC).isoformat(), description[:300],
                 json.dumps(list(params)), json.dumps(steps), source_run))
        if self.audit:
            self.audit.record("user", "recipe.save", name, meta={"version": v, "steps": len(steps)})
        return self.get(name)

    @dbcall
    def get(self, name, version=None) -> dict:
        q, a = "select * from recipe where name=?", [name]
        if version:
            q += " and version=?"
            a.append(version)
        r = self.st.conn.execute(q + " order by version desc limit 1", a).fetchone()
        if r is None:
            raise NotFound(f"recipe {name} not found")
        d = dict(r)
        d["params"], d["steps"] = json.loads(d["params"]), json.loads(d["steps"])
        return d

    @dbcall
    def list(self) -> list[dict]:
        rows = self.st.conn.execute("select name, max(version) v from recipe group by name order by name").fetchall()
        return [{k: x for k, x in self.get(r["name"]).items() if k != "steps"} for r in rows]

    @dbcall
    def versions(self, name) -> list[int]:
        return [r["version"] for r in self.st.conn.execute("select version from recipe where name=? order by version", (name,))]


@dataclass
class ReplayResult:
    status: str                      # done | awaiting_review | drift | error | denied
    index: int = 0                   # next step to run (for resume)
    detail: str = ""
    review_id: str | None = None
    log: list = field(default_factory=list)
    drift: dict | None = None        # the step that no longer matches the page (status == "drift")


class Replayer:
    def __init__(self, executor, mgr):
        self.ex, self.mgr = executor, mgr

    @aio.dual
    async def run(self, recipe: dict, params: dict, ctx: Ctx | None = None, tracker: TaintTracker | None = None,
                  start=0, session_id=None) -> ReplayResult:
        ctx = ctx or Ctx()
        tracker = tracker or TaintTracker()
        missing = [p for p in recipe["params"] if p not in params]
        if missing:
            raise Validation(f"missing parameters: {', '.join(missing)}")
        out = ReplayResult("done", len(recipe["steps"]))
        sid = session_id
        for i in range(start, len(recipe["steps"])):
            step = recipe["steps"][i]
            args = {k: fill(v, params) for k, v in step["args"].items()}
            if sid:
                args["session_id"] = sid
            if step["tool"] in NEEDS_TARGET:
                try:
                    sid = sid or self.mgr.default_session()
                    elements = (await self.mgr.snapshot(sid))["elements"]
                except Exception as e:  # noqa: BLE001 - no page yet / closed session
                    return ReplayResult("error", i, f"no page to act on: {getattr(e, 'message', str(e))}", log=out.log)
                target = step["target"] if step["target"].get("role") else parse_selector(step["target"].get("selector", ""))
                el = find_target(elements, target)
                if el is None:
                    wanted = selector_of(target)
                    near = [selector_of(e) for e in elements if e["role"] == target["role"]] or [selector_of(e) for e in elements]
                    drift = {"index": i, "tool": step["tool"], "wanted": wanted, "candidates": near[:5]}
                    return ReplayResult("drift", i, f"step {i + 1} ({step['tool']}): could not find {wanted}",
                                        log=out.log, drift=drift)
                args["ref"] = el["ref"]
                args["session_id"] = sid
            res = await acall(self.ex.execute, step["tool"], args, ctx, tracker)
            out.log.append({"i": i, "tool": step["tool"], "status": res.status})
            if res.status == "ok" and step["tool"] == "browser_open":
                sid = self.mgr.default_session()
            if res.status == "review":
                return ReplayResult("awaiting_review", i + 1, res.reason, res.review_id, out.log)
            if res.status == "denied":
                return ReplayResult("denied", i, res.reason, log=out.log)
            if res.status in ("error", "uncertain"):
                return ReplayResult("error", i, res.reason or res.error_code or "step failed", log=out.log)
        return out

"""Goal decomposition (DB-X2): H1 (Claude) splits a goal into milestones and first tasks as a PROPOSAL the user approves -
nothing is created, scheduled or started before `approve`. Also reports progress velocity and a stall flag."""
import datetime
import json
import re

from .errors import NotFound, Validation
from .store import dbcall
from .xcall import xcall

SCHEMA = """
create table if not exists goal_proposal(
  id integer primary key autoincrement, goal_id integer not null, plan text not null, status text not null default 'proposed',
  created_at text not null);
"""
WINDOW_DAYS = 28
STALL_DAYS = 14
MAX_ITEMS = 8


def _now():
    return datetime.datetime.now(datetime.UTC)


class GoalPlanner:
    def __init__(self, store, goals, todo, ask, today=datetime.date.today):
        """`ask(kind, prompt) -> str` is the H1 model (sync or async)."""
        self.st, self.goals, self.todo, self.ask, self.today = store, goals, todo, ask, today
        store.conn.executescript(SCHEMA)

    @staticmethod
    def _parse(raw) -> dict:
        m = re.search(r"\{.*\}", raw or "", re.S)
        try:
            d = json.loads(m.group(0)) if m else None
        except ValueError:
            d = None
        if not isinstance(d, dict):
            raise Validation("The planner did not return a usable plan.", "Try again, or add milestones by hand.")
        ms = [{"title": str(x.get("title", "")).strip()[:160], "due_days": int(x.get("due_days") or 0)} for x in d.get("milestones", [])
              if isinstance(x, dict) and str(x.get("title", "")).strip()][:MAX_ITEMS]
        ts = [{"title": str(x.get("title", "")).strip()[:200], "milestone": x.get("milestone")} for x in d.get("tasks", [])
              if isinstance(x, dict) and str(x.get("title", "")).strip()][:MAX_ITEMS]
        if not ms and not ts:
            raise Validation("The planner returned an empty plan.", "Try again with a clearer goal.")
        return {"milestones": ms, "tasks": ts}

    async def propose(self, goal_id: int) -> dict:
        g = await xcall(self.goals.get, goal_id)
        prompt = (f"Goal: {g['title']}\nOutcome wanted: {g.get('outcome') or 'not stated'}\nTarget date: {g.get('target_date') or 'none'}\n"
                  f"Already planned milestones: {', '.join(m['title'] for m in g['milestones']) or 'none'}\n\n"
                  'Split this into 3-7 milestones (with due_days from today) and up to 5 concrete first tasks as JSON: '
                  '{"milestones": [{"title": "...", "due_days": 14}], "tasks": [{"title": "...", "milestone": 1}]}')
        plan = self._parse(await xcall(self.ask, "goal_plan", prompt))
        return await xcall(self._save, goal_id, plan)

    @dbcall
    def _save(self, goal_id, plan) -> dict:
        with self.st.conn:
            c = self.st.conn.execute("insert into goal_proposal(goal_id,plan,created_at) values(?,?,?)", (goal_id, json.dumps(plan), _now().isoformat()))
        return self.get(c.lastrowid)

    @dbcall
    def get(self, pid: int) -> dict:
        r = self.st.conn.execute("select * from goal_proposal where id=?", (pid,)).fetchone()
        if r is None:
            raise NotFound(f"proposal {pid} not found")
        return {"id": r["id"], "goal_id": r["goal_id"], "status": r["status"], **json.loads(r["plan"])}

    @dbcall
    def approve(self, pid: int, milestones: list[int] | None = None, tasks: list[int] | None = None) -> dict:
        """Create the chosen (default: all) milestones and to-dos, 1-based indexes into the proposal."""
        p = self.get(pid)
        if p["status"] != "proposed":
            raise Validation("This proposal was already decided.")
        pick_m = range(1, len(p["milestones"]) + 1) if milestones is None else milestones
        pick_t = range(1, len(p["tasks"]) + 1) if tasks is None else tasks
        for i in pick_m:
            m = p["milestones"][i - 1]
            due = (self.today() + datetime.timedelta(days=m["due_days"])).isoformat() if m["due_days"] > 0 else ""
            try:
                self.goals.add_milestone(p["goal_id"], m["title"], due)
            except Validation:   # a due date past the goal's target: keep the milestone, drop the date
                self.goals.add_milestone(p["goal_id"], m["title"], "")
        for i in pick_t:
            self.todo.add(p["tasks"][i - 1]["title"], source="goal_plan", goal_id=p["goal_id"])
        self._set(pid, "approved")
        return self.get(pid)

    @dbcall
    def reject(self, pid: int) -> dict:
        if self.get(pid)["status"] != "proposed":
            raise Validation("This proposal was already decided.")
        self._set(pid, "rejected")
        return self.get(pid)

    def _set(self, pid, status):
        with self.st.conn:
            self.st.conn.execute("update goal_proposal set status=? where id=?", (status, pid))

    @dbcall
    def velocity(self, goal_id: int) -> dict:
        """Milestones finished per week over the last 28 days, an ETA for the rest, and a stall flag (open work but
        nothing finished for 14 days)."""
        g = self.goals.get(goal_id)
        ms = g["milestones"]
        now = _now()
        done_at = [datetime.datetime.fromisoformat(m["done_at"]) for m in ms if m["status"] == "done" and m["done_at"]]
        recent = [d for d in done_at if (now - d).days < WINDOW_DAYS]
        per_week = round(len(recent) / (WINDOW_DAYS / 7), 2)
        remaining = sum(1 for m in ms if m["status"] != "done")
        last = max(done_at) if done_at else datetime.datetime.fromisoformat(g["created_at"])
        stalled = remaining > 0 and g["status"] == "active" and (now - last.replace(tzinfo=last.tzinfo or datetime.UTC)).days >= STALL_DAYS
        return {"done": len(ms) - remaining, "remaining": remaining, "per_week": per_week, "stalled": stalled,
                "eta_days": round(remaining / per_week * 7) if per_week and remaining else None}

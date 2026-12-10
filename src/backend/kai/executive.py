"""Executive function (DB-X1): one ranked answer to "what should I do next?" across goals, tasks, ideas, mail follow-ups
and watches. Deterministic and explained - every item carries the reason it scored what it did.

    score = urgency x importance / effort

Weights (documented, not learned):
  urgency   dated: overdue 1.0 | < 24 h 0.9 | < 48 h 0.8 | < 7 d 0.5 | later 0.2
            undated: waiting time grows it, 0.1 + age_days/30, capped at 0.6; a stalled goal (no progress >= 7 days) 0.7;
            a fresh watch alert 0.6; an idea never exceeds 0.1
  importance  given per item; defaults by kind: goal 0.9, mail 0.8, task 0.7, watch 0.5, idea 0.3
  effort    rough hours, floor 0.25; a goal's effort is what remains: 1 + 4 x (1 - progress)"""
import datetime
from dataclasses import dataclass, field

DEFAULT_IMPORTANCE = {"goal": 0.9, "mail": 0.8, "task": 0.7, "watch": 0.5, "idea": 0.3}
STALL_DAYS = 7


@dataclass
class Item:
    kind: str                      # goal | task | idea | mail | watch
    ref: str
    title: str
    due: str | None = None         # ISO timestamp
    importance: float | None = None
    effort: float | None = None    # hours
    age_days: float = 0.0
    progress: float | None = None  # goals: 0..1
    stalled_days: float = 0.0      # goals: days since last progress
    score: float = 0.0
    reason: str = ""
    meta: dict = field(default_factory=dict)


def _hours_until(due, now):
    try:
        d = datetime.datetime.fromisoformat(due)
    except (TypeError, ValueError):
        return None
    return ((d if d.tzinfo else d.replace(tzinfo=datetime.UTC)) - now).total_seconds() / 3600


def _urgency(it, now) -> tuple[float, str]:
    h = _hours_until(it.due, now) if it.due else None
    if h is not None:
        if h < 0:
            return 1.0, f"overdue by {abs(h) / 24:.0f} day(s)" if abs(h) >= 24 else f"overdue by {abs(h):.0f} h"
        if h < 24:
            return 0.9, f"due in {h:.0f} h"
        if h < 48:
            return 0.8, f"due in {h:.0f} h"
        if h < 24 * 7:
            return 0.5, f"due in {h / 24:.0f} days"
        return 0.2, f"due in {h / 24:.0f} days"
    if it.kind == "idea":
        return 0.1, "an idea, no deadline"
    if it.kind == "goal" and it.stalled_days >= STALL_DAYS:
        return 0.7, f"no progress for {it.stalled_days:.0f} days"
    if it.kind == "watch" and it.age_days < 1:
        return 0.6, "fresh alert"
    return min(0.6, 0.1 + it.age_days / 30), f"waiting {it.age_days:.0f} day(s)" if it.age_days >= 1 else "new"


def score(it: Item, now) -> tuple[float, str]:
    urgency, why = _urgency(it, now)
    importance = DEFAULT_IMPORTANCE.get(it.kind, 0.5) if it.importance is None else it.importance
    if it.effort is not None:
        effort = it.effort
    elif it.kind == "goal":
        effort = 1 + 4 * (1 - (it.progress or 0.0))
    else:
        effort = {"idea": 3.0, "mail": 0.5, "watch": 0.25}.get(it.kind, 2.0)
    effort = max(0.25, effort)
    s = urgency * importance / effort
    return round(s, 4), f"{why} · importance {importance:g} · effort {effort:g} h"


def rank(items, now=None, limit=None, kinds=None) -> list[Item]:
    now = now or datetime.datetime.now(datetime.UTC)
    out = []
    for it in items:
        if kinds and it.kind not in kinds:
            continue
        it.score, it.reason = score(it, now)
        out.append(it)
    out.sort(key=lambda i: (-i.score, i.kind, i.ref))   # ties break the same way every time
    return out[:limit] if limit else out


def _age(ts, now):
    try:
        t = datetime.datetime.fromisoformat(ts)
        return max(0.0, ((now - (t if t.tzinfo else t.replace(tzinfo=datetime.UTC))).total_seconds()) / 86400)
    except (TypeError, ValueError):
        return 0.0


class Executive:
    """Reads the live stores. Tables that do not exist yet (fresh install, feature off) simply contribute nothing."""

    def __init__(self, store, clock=lambda: datetime.datetime.now(datetime.UTC)):
        self.st, self.clock = store, clock

    def _rows(self, sql, args=()):
        try:
            return self.st.conn.execute(sql, args).fetchall()
        except Exception:  # noqa: BLE001 - a missing table is "nothing to rank", never an error
            return []

    def collect(self) -> list[Item]:
        now = self.clock()
        return [
            *(Item("goal", str(g["id"]), g["title"], progress=g["progress"] or 0.0, stalled_days=_age(g["updated_at"], now))
              for g in self._rows("select id,title,progress,updated_at from goal where status='active'")),
            *(Item("task", str(t["id"]), t["message"][:100], age_days=_age(t["created_at"], now))
              for t in self._rows("select id,message,created_at from task where status not in ('Done','Failed','Cancelled')")),
            *(Item("task", f"todo:{t['id']}", t["title"][:100], due=t["due"] or None, age_days=_age(t["created_at"], now))
              for t in self._rows("select id,title,due,created_at from todo where done=0")),
            *(Item("idea", str(c["id"]), c["title"], age_days=_age(c["created_at"], now))
              for c in self._rows("select id,title,created_at from card where kind='idea' and dismissed=0 and read=0 order by id desc limit 20")),
            *(Item("mail", str(m["id"]), m["title"], age_days=_age(m["ts"], now))
              for m in self._rows("select id,title,ts from inbox where category in ('mail','needs_you') and read=0 and dismissed=0")),
            *(Item("watch", str(w["id"]), w["name"], age_days=_age(w["last_check"], now))
              for w in self._rows("select id,name,last_check from watch where status='active' and alerts>0 order by id desc limit 20")),
        ]

    def rank(self, limit=None, kinds=None) -> list[Item]:
        return rank(self.collect(), self.clock(), limit, kinds)

    def top_card(self, n=3) -> tuple[str, str] | None:
        """(title, body) of the "Top 3 for today" card, or None when there is nothing to rank."""
        top = self.rank(limit=n)
        if not top:
            return None
        return "Top 3 for today", "\n".join(f"{i}. {t.title} - {t.reason}" for i, t in enumerate(top, 1))

    def weekly_review(self, days=7) -> tuple[str, str]:
        """(title, body): what got done, what slipped, what the brain learned in the last `days`."""
        now = self.clock()
        since = (now - datetime.timedelta(days=days)).isoformat()
        done = [r["message"][:80] for r in self._rows("select message from task where status='Done' and done_at>=? order by done_at desc", (since,))]
        slipped = [f"{i.title} ({i.reason.split(' · ')[0]})" for i in self.rank()
                   if i.reason.startswith("overdue") or "no progress" in i.reason][:5]
        n_mem = (self._rows("select count(*) n from memory where created_at>=? and deleted=0", (since,)) or [{"n": 0}])[0]["n"]
        n_les = (self._rows("select count(*) n from cortex_memory where context like 'lesson:%' and created_at>=? and deprecated_at is null", (since,)) or [{"n": 0}])[0]["n"]
        lines = [f"Done ({len(done)}): " + ("; ".join(done[:5]) if done else "nothing finished this week"),
                 "Slipped: " + ("; ".join(slipped) if slipped else "nothing"),
                 f"Learned: {n_mem} new memories, {n_les} lessons from failed runs to review"]
        return "Your week in review", "\n".join(lines)

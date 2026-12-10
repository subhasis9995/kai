"""Proactive triggers (DB-X4): the assistant speaks first, but sparingly. Three triggers - a to-do due within 48 h, an
active goal with no progress for a week, an unread mail item waiting more than a day - each become ONE inbox item, keyed
so a re-run never repeats it. Nothing is created during quiet hours (it is picked up on the next run, not lost)."""
import datetime

from .executive import _age, _hours_until

DEADLINE_H = 48
STALL_DAYS = 7
MAIL_WAIT_H = 24


class Proactive:
    def __init__(self, store, inbox, clock=lambda: datetime.datetime.now(datetime.UTC)):
        self.st, self.inbox, self.clock = store, inbox, clock

    def _rows(self, sql, args=()):
        try:
            return self.st.conn.execute(sql, args).fetchall()
        except Exception:  # noqa: BLE001 - a table that does not exist yet has nothing to say
            return []

    def _triggers(self, now) -> list[dict]:
        out = []
        for t in self._rows("select id,title,due from todo where done=0 and due<>''"):
            h = _hours_until(t["due"], now)
            if h is not None and h < DEADLINE_H:
                when = f"overdue by {abs(h) / 24:.0f} day(s)" if h < -24 else f"overdue by {abs(h):.0f} h" if h < 0 else f"due in {h:.0f} h"
                out.append({"kind": "deadline", "category": "goal", "title": f"{t['title']} - {when}", "body": "",
                            "link": "/todo", "dedupe": f"pro:deadline:{t['id']}"})
        for g in self._rows("select id,title,updated_at from goal where status='active'"):
            d = _age(g["updated_at"], now)
            if d >= STALL_DAYS:
                week = now.isocalendar()
                out.append({"kind": "stalled", "category": "goal", "title": f"Goal stalled: {g['title']}",
                            "body": f"No progress for {d:.0f} days. Want to break it into a smaller next step?", "link": "/goals",
                            "dedupe": f"pro:stalled:{g['id']}:{week.year}-{week.week}"})
        out.extend({"kind": "mail", "category": "mail", "title": f"Still unanswered: {m['title']}", "body": "", "link": "/inbox",
                    "dedupe": f"pro:mail:{m['id']}"}
                   for m in self._rows("select id,title,ts from inbox where category='mail' and read=0 and dismissed=0 "
                                       "and (dedupe is null or dedupe not like 'pro:%')")
                   if _age(m["ts"], now) * 24 >= MAIL_WAIT_H)
        return out

    def run(self) -> list[dict]:
        """-> the triggers that produced a NEW inbox item this time."""
        now = self.clock()
        if self.inbox.in_quiet_hours(now):
            return []
        return [t for t in self._triggers(now)
                if self.inbox.add(t["category"], t["title"], t["body"], t["link"], dedupe=t["dedupe"]) is not None]

"""Emergent pursuit (PTR-34): several loose threads about the same thing become ONE proposal to pursue it. Never created by itself;
a declined proposal is not made again for 60 days."""
from __future__ import annotations

import datetime
import hashlib
import json
from collections import Counter

from ..errors import NotFound, Validation
from . import match
from .pursue import apply as apply_draft
from .store import ThreadStore

WINDOW_DAYS, DECLINE_DAYS, MIN_THREADS, FLOOR = 21, 60, 3, 0.2
_SCHEMA = """create table if not exists thread_proposal(
  id integer primary key autoincrement, signature text not null, title text not null, refs text not null default '[]',
  state text not null default 'open', created_at text not null, decided_at text not null default '');
create index if not exists thread_proposal_sig on thread_proposal(signature, state);"""


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.UTC)


class Proposals:
    def __init__(self, threads: ThreadStore):
        self.ts = threads
        with threads.st.conn:
            threads.st.conn.executescript(_SCHEMA)

    def _cluster(self, rows: list[dict]) -> list[list[dict]]:
        words = {r["id"]: match.tokens(f"{r['title']} {' '.join(self.ts.note(r['id'])['tags'])}") for r in rows}
        groups: list[list[dict]] = []
        for r in rows:
            for g in groups:
                if any(match.dice(words[r["id"]], words[m["id"]]) >= FLOOR for m in g):
                    g.append(r)
                    break
            else:
                groups.append([r])
        return [g for g in groups if len(g) >= MIN_THREADS]

    def run(self, now: datetime.datetime | None = None) -> list[dict]:
        """Look at the last three weeks of loose threads; -> the proposals made now (at most one per cluster, none for a recent decline)."""
        now = now or _now()
        since = (now - datetime.timedelta(days=WINDOW_DAYS)).isoformat()
        pursued = {t["id"] for t in self.ts.list(stage="pursued", limit=500)}
        loose = [t for t in self.ts.list(limit=500) if t["stage"] in ("captured", "shaped") and t["state"] == "open" and t["created_at"] >= since and t["id"] not in pursued]
        made = []
        conn = self.ts.st.conn
        for g in self._cluster(loose):
            common = Counter(w for r in g for w in match.tokens(r["title"])).most_common(3)
            sig = hashlib.sha1(" ".join(sorted(w for w, _ in common)).encode()).hexdigest()[:12]
            recent = (now - datetime.timedelta(days=DECLINE_DAYS)).isoformat()
            if conn.execute("select 1 from thread_proposal where signature=? and (state='open' or (state='declined' and decided_at>=?))", (sig, recent)).fetchone():
                continue
            topic = " ".join(w for w, _ in common[:2]) or g[0]["title"][:40]
            with conn:
                pid = conn.execute("insert into thread_proposal(signature,title,refs,created_at) values(?,?,?,?)",
                                   (sig, f"You have {len(g)} threads about {topic}. Pursue it?", json.dumps(sorted((r["ref_label"] for r in g), key=lambda x: int(x[2:]))), now.isoformat())).lastrowid
            made.append(self.get(pid))
        return made

    def get(self, pid: int) -> dict:
        r = self.ts.st.conn.execute("select * from thread_proposal where id=?", (int(pid),)).fetchone()
        if r is None:
            raise NotFound(f"proposal {pid} not found")
        return dict(r) | {"refs": json.loads(r["refs"])}

    def open(self) -> list[dict]:
        return [dict(r) | {"refs": json.loads(r["refs"])} for r in self.ts.st.conn.execute("select * from thread_proposal where state='open' order by id")]

    def decide(self, pid: int, accept: bool, *, session: str = "") -> dict:
        p = self.get(pid)
        if p["state"] != "open":
            raise Validation(f"that proposal is already {p['state']}")
        conn, now = self.ts.st.conn, _now().isoformat()
        if not accept:
            with conn:
                conn.execute("update thread_proposal set state='declined', decided_at=? where id=?", (now, p["id"]))
            return self.get(pid)
        title = p["title"].removeprefix("You have ").split(" threads about ")[-1].removesuffix(". Pursue it?").strip().capitalize()
        t = self.ts.create(f"Get on top of {title}", "", author="kai", actor="kai", origin="proactive", session=session)
        apply_draft(self.ts, t["id"], {"outcome": t["title"], "why": f"{len(p['refs'])} separate captures point at it."}, session=session)
        for ref in p["refs"]:
            self.ts.link(t["id"], "thread", ref, rel="part of", author="user", session=session)
        with conn:
            conn.execute("update thread_proposal set state='accepted', decided_at=? where id=?", (now, p["id"]))
        return self.get(pid) | {"thread": t["ref_label"]}

"""Preference model (DB-L4): what the user's own signals say about how the assistant should behave, turned into PROPOSALS.
Nothing here edits the profile - `accept` does, after the user says yes. Signals: thumbs on news cards (topics to add or
drop) and "too long / shorter" notes on answers (tone). A declined proposal is never offered again."""
import datetime
import json

from .errors import NotFound, Validation
from .store import dbcall

SCHEMA = """
create table if not exists pref_proposal(
  id integer primary key autoincrement, field text not null, change text not null, reason text not null,
  status text not null default 'proposed', created_at text not null, unique(field, change));
"""
MIN_SIGNALS = 3
_SHORT_WORDS = ("too long", "shorter", "shorten", "too wordy", "too much", "brief", "concise")


class PreferenceModel:
    def __init__(self, store, profile, cards, feedback):
        self.st, self.profile, self.cards, self.fb = store, profile, cards, feedback
        store.conn.executescript(SCHEMA)

    @dbcall
    def _card_signals(self) -> dict:
        out: dict[str, dict] = {}
        for r in self.st.conn.execute(
                "select c.category cat, f.signal sig from brain_feedback f join card c on c.id=cast(f.ref as integer) "
                "where f.target='card' and f.signal in ('up','down') and c.category<>''"):
            out.setdefault(r["cat"], {"up": 0, "down": 0})[r["sig"]] += 1
        return out

    @dbcall
    def _short_notes(self) -> int:
        return sum(1 for r in self.st.conn.execute("select note from brain_feedback where target='answer' and signal in ('down','wrong','edit')")
                   if any(w in (r["note"] or "").lower() for w in _SHORT_WORDS))

    @dbcall
    def _add(self, field, change, reason):
        key = json.dumps(change, sort_keys=True)
        if self.st.conn.execute("select 1 from pref_proposal where field=? and change=?", (field, key)).fetchone():
            return None   # pending, accepted or declined: never offered twice
        with self.st.conn:
            c = self.st.conn.execute("insert into pref_proposal(field,change,reason,created_at) values(?,?,?,?)",
                                     (field, key, reason, datetime.datetime.now(datetime.UTC).isoformat()))
        return self.get(c.lastrowid)

    def propose(self) -> list[dict]:
        p = self.profile.get()
        found = []   # (field, change, reason)
        for cat, n in self._card_signals().items():
            if n["up"] >= MIN_SIGNALS and n["up"] > n["down"] and cat not in p.topics:
                found.append(("topics", {"add": cat}, f"You liked {n['up']} '{cat}' stories."))
            if n["down"] >= MIN_SIGNALS and n["down"] > n["up"] and cat in p.topics:
                found.append(("topics", {"remove": cat}, f"You marked {n['down']} '{cat}' stories as not useful."))
        if self._short_notes() >= MIN_SIGNALS and p.tone != "concise":
            found.append(("tone", {"set": "concise"}, "You said several answers were too long."))
        made = []
        for field, change, reason in found:
            prop = self._add(field, change, reason)
            if prop is not None:
                made.append(prop)
                self.cards.upsert(uid=f"pref:{prop['id']}", day=datetime.date.today().isoformat(), kind="info", category="preference",
                                  title=_title(field, change), body=reason + "\nNothing changes unless you accept this suggestion.")
        return made

    @dbcall
    def get(self, pid) -> dict:
        r = self.st.conn.execute("select * from pref_proposal where id=?", (pid,)).fetchone()
        if r is None:
            raise NotFound(f"suggestion {pid} not found")
        return {**dict(r), "change": json.loads(r["change"])}

    @dbcall
    def pending(self) -> list[dict]:
        return [self.get(r["id"]) for r in self.st.conn.execute("select id from pref_proposal where status='proposed' order by id")]

    def accept(self, pid) -> dict:
        p = self.get(pid)
        if p["status"] != "proposed":
            raise Validation("This suggestion was already decided.")
        cur = self.profile.get()
        ch = p["change"]
        if p["field"] == "topics":
            topics = [t for t in cur.topics if t != ch.get("remove")]
            if ch.get("add") and ch["add"] not in topics:
                topics.append(ch["add"])
            self.profile.update({"topics": topics})
        elif p["field"] == "tone":
            self.profile.update({"tone": ch["set"]})
        self._set(pid, "accepted")
        return self.get(pid)

    def decline(self, pid) -> dict:
        if self.get(pid)["status"] != "proposed":
            raise Validation("This suggestion was already decided.")
        self._set(pid, "declined")
        return self.get(pid)

    @dbcall
    def _set(self, pid, status):
        with self.st.conn:
            self.st.conn.execute("update pref_proposal set status=? where id=?", (status, pid))


def _title(field, change) -> str:
    if field == "topics":
        return f"Add '{change['add']}' to your news topics?" if "add" in change else f"Stop showing '{change['remove']}' news?"
    return f"Make answers {change['set']}?"

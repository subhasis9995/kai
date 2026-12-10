"""Entities (DB-G1): who/what the user's life is made of - person, org, project, place, date, file. An L-tier extractor
returns `[{name, type, aliases}]`; the output is validated, and bad JSON twice falls back to a plain regex pass. Stored in
`cortex_entity` with an alias table; the user-confirmed `alias_of` triples the chat already writes are migrated in."""
import datetime
import json
import re
from difflib import SequenceMatcher

from .memory import _cos
from .store import dbcall
from .xcall import xcall

TYPES = ("person", "org", "project", "place", "date", "file", "other")
FUZZY_MIN = 0.85
LINK_COS = 0.75
SCHEMA = """
create table if not exists cortex_entity(
  id integer primary key autoincrement, name text not null, norm text not null, type text not null default 'other',
  created_at text not null);
create table if not exists cortex_entity_alias(
  alias text primary key, entity_id integer not null references cortex_entity(id));
"""
_FILE = re.compile(r"\b[\w-]+(?:\.[\w-]+)*\.(?:pdf|docx?|xlsx?|csv|txt|png|jpe?g|py|md|json|pptx?)\b", re.I)
_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_CAP = re.compile(r"\b[A-Z][a-z]+(?:[ \t]+[A-Z][a-z]+)*\b")
_STARTERS = {"the", "a", "an", "call", "met", "meet", "ask", "tell", "email", "mail", "send", "please", "hi", "hello", "dear", "thanks", "thank",
             "this", "that", "we", "you", "it", "re", "fwd", "today", "tomorrow", "yesterday", "remind", "book", "open", "find", "check", "see"}


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (s or "").lower())


def regex_entities(text: str) -> list[dict]:
    out, seen = [], set()

    def add(name, typ):
        if name.lower() not in seen:
            seen.add(name.lower())
            out.append({"name": name, "type": typ, "aliases": []})
    for m in _FILE.finditer(text):
        add(m.group(0), "file")
    for m in _DATE.finditer(text):
        add(m.group(0), "date")
    for m in _CAP.finditer(text):
        name = m.group(0)
        before = text[:m.start()].rstrip()
        if not before or before[-1] in ".!?\n":   # sentence-initial capital is grammar: a lone word, or a leading verb/greeting, is not a name
            words = name.split()
            if len(words) == 1 or words[0].lower() in _STARTERS:
                name = " ".join(words[1:])
        if name and not _FILE.fullmatch(name):
            add(name, "other")
    return out


def _validate(data) -> list[dict]:
    out = []
    items = data.get("entities") if isinstance(data, dict) else data
    for e in items if isinstance(items, list) else []:
        if not isinstance(e, dict):
            continue
        name, typ = str(e.get("name") or "").strip()[:80], str(e.get("type") or "other").strip().lower()
        if not name or typ not in TYPES:
            continue
        al = [str(a).strip()[:80] for a in (e.get("aliases") or []) if str(a).strip()] if isinstance(e.get("aliases"), list) else []
        out.append({"name": name, "type": typ, "aliases": al[:5]})
    return out[:20]


async def extract_entities(text: str, ask=None) -> list[dict]:
    """`ask(kind, prompt) -> str` is the L-tier model. Two bad replies -> regex. No model -> regex."""
    if ask is not None:
        prompt = ("List the people, organisations, projects, places, dates and files in this text as JSON "
                  f'{{"entities": [{{"name": "...", "type": "person|org|project|place|date|file", "aliases": []}}]}}.\n\nText:\n{text[:2000]}')
        for _ in range(2):
            try:
                raw = await xcall(ask, "entity_extract", prompt)
                m = re.search(r"(\{.*\}|\[.*\])", raw or "", re.S)
                got = _validate(json.loads(m.group(0))) if m else []
            except Exception:  # noqa: BLE001 - bad JSON / provider hiccup: try again, then regex
                continue
            if got:
                return got
    return regex_entities(text)


class EntityStore:
    def __init__(self, store):
        self.st = store
        store.conn.executescript(SCHEMA)

    def _by_alias(self, n):
        r = self.st.conn.execute("select entity_id from cortex_entity_alias where alias=?", (n,)).fetchone()
        return r["entity_id"] if r else None

    def _fuzzy(self, n, typ):
        best, best_id = FUZZY_MIN, None
        for r in self.st.conn.execute("select id, norm, type from cortex_entity"):
            if typ not in (r["type"], "other") and r["type"] != "other":
                continue
            s = SequenceMatcher(None, n, r["norm"]).ratio()
            if s >= best:
                best, best_id = s, r["id"]
        return best_id

    @dbcall
    def upsert(self, name, typ="other", aliases=()) -> int:
        """Entity id for `name`: an existing one by alias, exact name or near-identical spelling, else a new one."""
        n = norm(name)
        if not n:
            raise ValueError("empty entity name")
        eid = self._by_alias(n) or self._fuzzy(n, typ)
        with self.st.conn:
            if eid is None:
                eid = self.st.conn.execute("insert into cortex_entity(name,norm,type,created_at) values(?,?,?,?)",
                                           (name.strip(), n, typ, datetime.datetime.now(datetime.UTC).isoformat())).lastrowid
            elif typ != "other":
                self.st.conn.execute("update cortex_entity set type=? where id=? and type='other'", (typ, eid))
            for a in (name, *aliases):
                na = norm(a)
                if na:
                    self.st.conn.execute("insert or ignore into cortex_entity_alias(alias, entity_id) values(?,?)", (na, eid))
        return eid

    @dbcall
    def get(self, eid) -> dict | None:
        r = self.st.conn.execute("select * from cortex_entity where id=?", (eid,)).fetchone()
        if not r:
            return None
        d = dict(r)
        d["aliases"] = sorted(a["alias"] for a in self.st.conn.execute("select alias from cortex_entity_alias where entity_id=?", (eid,)) if a["alias"] != d["norm"])
        return d

    @dbcall
    def find(self, name) -> dict | None:
        eid = self._by_alias(norm(name))
        return self.get(eid) if eid else None

    @dbcall
    def migrate_alias_of(self, cortex) -> int:
        """Fold the chat's user-confirmed `alias_of` triples (typo -> real name) into the alias table. Idempotent."""
        n = 0
        for r in cortex.st.conn.execute("select subject, object from cortex_memory where predicate='alias_of' and deprecated_at is null"):
            if self._by_alias(norm(r["subject"])) is None:
                self.upsert(r["object"], "other", [r["subject"]])
                n += 1
        return n

    # ------------------------------------------------------------------ linking (DB-G2)
    @dbcall
    def link(self, text, embed=None, k=2) -> list[dict]:
        """Entities a query/episode is about: exact alias first (any 1-3 word span), then a name token (first name), then
        embedding similarity >= 0.75. More than one candidate for the same cue -> top `k` kept, all flagged `ambiguous`."""
        words = re.findall(r"[A-Za-z0-9]+", text or "")
        spans = {norm("".join(words[i:i + n])) for n in (1, 2, 3) for i in range(len(words) - n + 1)} - {""}
        hits: dict[int, dict] = {}
        for sp in spans:   # 1. exact alias
            eid = self._by_alias(sp)
            if eid is not None:
                hits[eid] = {"id": eid, "match": "alias", "score": 1.0}
        if not hits:   # 2. a single word that is one word of a longer name ("Anita" -> Anita Sharma, Anita Rao)
            low = {w.lower() for w in words if len(w) > 2}
            for r in self.st.conn.execute("select id, name from cortex_entity"):
                if low & {w.lower() for w in re.findall(r"[A-Za-z0-9]+", r["name"]) if len(w) > 2} and len(r["name"].split()) > 1:
                    hits[r["id"]] = {"id": r["id"], "match": "token", "score": 0.9}
        if not hits and embed is not None:   # 3. meaning
            tag, q = embed(text)
            for r in self.st.conn.execute("select id, name from cortex_entity"):
                t, v = embed(r["name"])
                sim = _cos(q, v) if t == tag else 0.0
                if sim >= LINK_COS:
                    hits[r["id"]] = {"id": r["id"], "match": "embedding", "score": round(sim, 3)}
        ranked = sorted(hits.values(), key=lambda h: -h["score"])
        ambiguous = len(ranked) > 1 and ranked[0]["match"] != "alias"
        out = []
        for h in ranked[:k]:
            e = self.get(h["id"])
            out.append({**h, "name": e["name"], "type": e["type"], "ambiguous": bool(ambiguous)})
        return out

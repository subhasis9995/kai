"""Study storage (PST-02 / ST-2): every `study_*` table, typed rows, JSON columns decoded on read, legal status moves only.

One class over the shared SQLite connection. All methods are blocking; callers run them through `aio.run_blocking` or from the
pipeline's own worker steps. A new status column here is classified in `tests/test_work.py`."""
import datetime
import json
import uuid

from ..errors import Conflict, NotFound, Validation

SCHEMA = """
create table if not exists study_course(
  id text primary key, session text, topic text not null, subject text not null, mode text not null, level text not null, lang text not null default 'en',
  status text not null default 'scoping', step text not null default '', summary text not null default '', objectives text not null default '[]',
  outline text, est_cost real not null default 0, cost real not null default 0, budget real not null default 0, partial integer not null default 0,
  error text, flags text not null default '{}', created text not null, updated text not null, finished text);
create index if not exists study_course_updated on study_course(updated);
create table if not exists study_module(
  id text primary key, course text not null, idx integer not null, title text not null, summary text not null default '', status text not null default 'todo');
create index if not exists study_module_course on study_module(course, idx);
create table if not exists study_lesson(
  id text primary key, course text not null, module text not null, idx integer not null, title text not null, goal text not null default '',
  status text not null default 'todo', sections text not null default '[]', variants text not null default '{}', note_ids text not null default '[]', version integer not null default 0,
  words integer not null default 0, time_min integer not null default 0, general integer not null default 0, cost real not null default 0, error text, updated text not null);
create index if not exists study_lesson_course on study_lesson(course, module, idx);
create table if not exists study_source(
  id text primary key, course text not null, url text not null, title text not null default '', fetched text not null, trust text not null default 'web',
  text text not null default '');
create index if not exists study_source_course on study_source(course);
create table if not exists study_note(
  id text primary key, course text not null, source text, module text, text text not null, kind text not null default 'fact');
create index if not exists study_note_course on study_note(course, module);
create table if not exists study_asset(
  id text primary key, course text not null, lesson text, kind text not null, data text not null default '{}', alt text not null default '',
  attribution text not null default '', status text not null default 'ready', created text not null);
create index if not exists study_asset_course on study_asset(course, lesson);
create table if not exists study_quiz(
  id text primary key, course text not null, module text, lesson text, q text not null, difficulty text not null default 'medium');
create index if not exists study_quiz_course on study_quiz(course, module);
create table if not exists study_card(
  id text primary key, course text not null, lesson text, front text not null, back text not null, ease real not null default 2.5,
  interval_days real not null default 0, due text not null, reps integer not null default 0, lapses integer not null default 0);
create index if not exists study_card_due on study_card(course, due);
create table if not exists study_progress(
  course text not null, lesson text not null, section_idx integer not null default 0, done integer not null default 0, quiz_score real,
  last_seen text not null, primary key(course, lesson));
create table if not exists study_event(
  id integer primary key autoincrement, course text not null, lesson text, kind text not null, text text not null default '', at text not null);
create index if not exists study_event_course on study_event(course, id);
"""
COURSE_STATUS = ("scoping", "waiting", "researching", "outlining", "writing", "practice", "done", "failed", "cancelled", "interrupted")
ACTIVE = ("scoping", "waiting", "researching", "outlining", "writing", "practice")
STOPPED = ("failed", "cancelled", "interrupted")
LESSON_STATUS = ("todo", "writing", "ready", "failed", "skipped")
MODULE_STATUS = ("todo", "writing", "ready", "failed")
_COURSE_JSON = ("objectives", "outline", "flags")
_LESSON_JSON = ("sections", "variants", "note_ids")
_ORDER = {s: i for i, s in enumerate(ACTIVE)}
_EMPTY = {"flags": {}, "variants": {}, "objectives": [], "sections": [], "outline": None, "note_ids": []}


def _now() -> str:
    return datetime.datetime.now(datetime.UTC).isoformat()


def _id() -> str:
    return uuid.uuid4().hex[:12]


def _load(row, cols) -> dict:
    d = dict(row)
    for c in cols:
        if c in d:
            raw = d[c]
            d[c] = json.loads(raw) if raw not in (None, "") else _EMPTY[c]
    return d


class StudyStore:
    def __init__(self, store):
        self.st = store
        self.conn = store.conn
        self.conn.executescript(SCHEMA)

    # ---- courses ---------------------------------------------------------------------------------------------------
    def create_course(self, topic: str, subject: str, mode: str, level: str, lang: str = "en", session: str | None = None,
                      budget: float = 0.0, est_cost: float = 0.0) -> str:
        cid, now = _id(), _now()
        with self.conn:
            self.conn.execute("insert into study_course(id,session,topic,subject,mode,level,lang,budget,est_cost,created,updated) values(?,?,?,?,?,?,?,?,?,?,?)",
                              (cid, session, topic, subject, mode, level, lang, budget, est_cost, now, now))
        return cid

    def get_course(self, cid: str) -> dict:
        r = self.conn.execute("select * from study_course where id=?", (cid,)).fetchone()
        if r is None:
            raise NotFound(f"no study course {cid!r}")
        return _load(r, _COURSE_JSON)

    def list_courses(self, limit: int = 50) -> list[dict]:
        rows = self.conn.execute("select * from study_course order by updated desc limit ?", (limit,)).fetchall()
        return [_load(r, _COURSE_JSON) for r in rows]

    def update_course(self, cid: str, **f) -> None:
        self.get_course(cid)
        if "status" in f:
            raise Validation("Use move() to change a course status.")
        for k in _COURSE_JSON:
            if k in f:
                f[k] = None if f[k] is None else json.dumps(f[k])
        f["updated"] = _now()
        with self.conn:
            self.conn.execute(f"update study_course set {', '.join(f'{k}=?' for k in f)} where id=?", (*f.values(), cid))

    def set_session(self, cid: str, session: str) -> None:
        with self.conn:
            self.conn.execute("update study_course set session=? where id=?", (session, cid))

    def add_cost(self, cid: str, usd: float) -> float:
        with self.conn:
            self.conn.execute("update study_course set cost=cost+?, updated=? where id=?", (float(usd), _now(), cid))
        return float(self.conn.execute("select cost from study_course where id=?", (cid,)).fetchone()[0])

    def move(self, cid: str, status: str) -> None:
        """Forward along scoping -> ... -> practice, any active stage to a stopped one, a stopped course back to any stage, `done` to
        `writing`/`practice` (a lesson was added). Going back while active is a Conflict."""
        if status not in COURSE_STATUS:
            raise Validation(f"unknown course status {status!r}")
        cur = self.get_course(cid)["status"]
        ok = (cur == status
              or status in STOPPED or status == "done"
              or (cur in STOPPED and status in ACTIVE)
              or (cur == "done" and status in ("writing", "practice"))
              or (cur in _ORDER and status in _ORDER and _ORDER[status] >= _ORDER[cur])
              or (cur == "waiting" and status == "scoping"))
        if not ok:
            raise Conflict(f"A course cannot go from {cur} to {status}.")
        sets, args = "status=?, updated=?", [status, _now()]
        if status in ("done", *STOPPED):
            sets += ", finished=?"
            args.append(_now())
        elif cur in (*STOPPED, "done"):
            sets += ", finished=null, error=null"
        with self.conn:
            self.conn.execute(f"update study_course set {sets} where id=?", (*args, cid))

    def delete_course(self, cid: str) -> None:
        self.get_course(cid)
        with self.conn:
            for t in ("study_module", "study_lesson", "study_source", "study_note", "study_asset", "study_quiz", "study_card", "study_progress", "study_event"):
                self.conn.execute(f"delete from {t} where course=?", (cid,))   # noqa: S608 - fixed table names
            self.conn.execute("delete from study_course where id=?", (cid,))

    def mark_interrupted(self) -> int:
        """Startup: unfinished courses stop where they are; the user decides whether to resume (spending money again)."""
        running = [s for s in ACTIVE if s != "waiting"]
        ph = ",".join("?" for _ in running)
        with self.conn:
            cur = self.conn.execute(f"update study_course set status='interrupted', finished=?, error=coalesce(error,'app restarted') where status in ({ph})",   # noqa: S608
                                    (_now(), *running))
            self.conn.execute("update study_lesson set status='todo' where status='writing'")
            self.conn.execute("update study_module set status='todo' where status='writing'")
        return cur.rowcount

    # ---- modules and lessons ---------------------------------------------------------------------------------------
    def add_module(self, cid: str, idx: int, title: str, summary: str = "") -> str:
        mid = _id()
        with self.conn:
            self.conn.execute("insert into study_module(id,course,idx,title,summary) values(?,?,?,?,?)", (mid, cid, idx, title[:200], summary[:1000]))
        return mid

    def list_modules(self, cid: str) -> list[dict]:
        return [dict(r) for r in self.conn.execute("select * from study_module where course=? order by idx", (cid,))]

    def set_module(self, mid: str, **f) -> None:
        if "status" in f and f["status"] not in MODULE_STATUS:
            raise Validation(f"unknown module status {f['status']!r}")
        with self.conn:
            self.conn.execute(f"update study_module set {', '.join(f'{k}=?' for k in f)} where id=?", (*f.values(), mid))   # noqa: S608

    def add_lesson(self, cid: str, module: str, idx: int, title: str, goal: str = "", note_ids: list | None = None, time_min: int = 0, general: bool = False) -> str:
        lid = _id()
        with self.conn:
            self.conn.execute("insert into study_lesson(id,course,module,idx,title,goal,note_ids,time_min,general,updated) values(?,?,?,?,?,?,?,?,?,?)",
                              (lid, cid, module, idx, title[:200], goal[:500], json.dumps(note_ids or []), int(time_min), int(general), _now()))
        return lid

    def get_lesson(self, lid: str) -> dict:
        r = self.conn.execute("select * from study_lesson where id=?", (lid,)).fetchone()
        if r is None:
            raise NotFound(f"no lesson {lid!r}")
        return _load(r, _LESSON_JSON)

    def list_lessons(self, cid: str, module: str | None = None, with_sections: bool = True) -> list[dict]:
        q, a = "select * from study_lesson where course=?", [cid]
        if module:
            q, a = q + " and module=?", [*a, module]
        rows = self.conn.execute(q + " order by (select idx from study_module m where m.id=study_lesson.module), idx", a).fetchall()
        out = [_load(r, _LESSON_JSON) for r in rows]
        if not with_sections:
            for x in out:
                x.pop("sections", None)
                x.pop("variants", None)
        return out

    def set_lesson(self, lid: str, **f) -> None:
        self.get_lesson(lid)
        if "status" in f and f["status"] not in LESSON_STATUS:
            raise Validation(f"unknown lesson status {f['status']!r}")
        for k in _LESSON_JSON:
            if k in f:
                f[k] = json.dumps(f[k])
        if "sections" in f:
            f["version"] = self.conn.execute("select version from study_lesson where id=?", (lid,)).fetchone()[0] + 1
        f["updated"] = _now()
        with self.conn:
            self.conn.execute(f"update study_lesson set {', '.join(f'{k}=?' for k in f)} where id=?", (*f.values(), lid))   # noqa: S608

    # ---- sources and notes -----------------------------------------------------------------------------------------
    def add_source(self, cid: str, url: str, title: str = "", trust: str = "web", text: str = "") -> str:
        r = self.conn.execute("select id from study_source where course=? and url=?", (cid, url)).fetchone()
        if r:
            return r[0]
        sid = _id()
        with self.conn:
            self.conn.execute("insert into study_source(id,course,url,title,fetched,trust,text) values(?,?,?,?,?,?,?)", (sid, cid, url, title[:300], _now(), trust, text[:20000]))
        return sid

    def list_sources(self, cid: str, with_text: bool = False) -> list[dict]:
        out = [dict(r) for r in self.conn.execute("select * from study_source where course=? order by rowid", (cid,))]
        if not with_text:
            for x in out:
                x.pop("text", None)
        return out

    def add_note(self, cid: str, source: str | None, module: str | None, text: str, kind: str = "fact") -> str:
        nid = _id()
        with self.conn:
            self.conn.execute("insert into study_note(id,course,source,module,text,kind) values(?,?,?,?,?,?)", (nid, cid, source, module, text[:1500], kind))
        return nid

    def list_notes(self, cid: str, module: str | None = None) -> list[dict]:
        if module:
            rows = self.conn.execute("select * from study_note where course=? and (module=? or module is null) order by rowid", (cid, module)).fetchall()
        else:
            rows = self.conn.execute("select * from study_note where course=? order by rowid", (cid,)).fetchall()
        return [dict(r) for r in rows]

    def set_note_module(self, nid: str, module: str | None) -> None:
        with self.conn:
            self.conn.execute("update study_note set module=? where id=?", (module, nid))

    # ---- assets ----------------------------------------------------------------------------------------------------
    def add_asset(self, cid: str, lesson: str | None, kind: str, data: dict, alt: str = "", attribution: str = "", status: str = "ready") -> str:
        aid = _id()
        with self.conn:
            self.conn.execute("insert into study_asset(id,course,lesson,kind,data,alt,attribution,status,created) values(?,?,?,?,?,?,?,?,?)",
                              (aid, cid, lesson, kind, json.dumps(data), alt[:300], attribution[:300], status, _now()))
        return aid

    def get_asset(self, aid: str) -> dict:
        r = self.conn.execute("select * from study_asset where id=?", (aid,)).fetchone()
        if r is None:
            raise NotFound(f"no asset {aid!r}")
        d = dict(r)
        d["data"] = json.loads(d["data"])
        return d

    # ---- practice --------------------------------------------------------------------------------------------------
    def add_quiz(self, cid: str, module: str | None, lesson: str | None, q: dict, difficulty: str = "medium") -> str:
        qid = _id()
        with self.conn:
            self.conn.execute("insert into study_quiz(id,course,module,lesson,q,difficulty) values(?,?,?,?,?,?)", (qid, cid, module, lesson, json.dumps(q), difficulty))
        return qid

    def list_quiz(self, cid: str, module: str | None = None, lesson: str | None = None) -> list[dict]:
        q, a = "select * from study_quiz where course=?", [cid]
        if module:
            q, a = q + " and module=?", [*a, module]
        if lesson:
            q, a = q + " and lesson=?", [*a, lesson]
        return [{**dict(r), "q": json.loads(r["q"])} for r in self.conn.execute(q + " order by rowid", a)]

    def add_card(self, cid: str, lesson: str | None, front: str, back: str) -> str:
        kid = _id()
        with self.conn:
            self.conn.execute("insert into study_card(id,course,lesson,front,back,due) values(?,?,?,?,?,?)", (kid, cid, lesson, front[:400], back[:800], _now()))
        return kid

    def list_cards(self, cid: str | None = None, due_before: str | None = None, limit: int = 200) -> list[dict]:
        q, a = "select * from study_card where 1=1", []
        if cid:
            q, a = q + " and course=?", [*a, cid]
        if due_before:
            q, a = q + " and due<=?", [*a, due_before]
        return [dict(r) for r in self.conn.execute(q + " order by due, rowid limit ?", (*a, limit))]

    def update_card(self, kid: str, **f) -> None:
        with self.conn:
            self.conn.execute(f"update study_card set {', '.join(f'{k}=?' for k in f)} where id=?", (*f.values(), kid))   # noqa: S608

    def get_card(self, kid: str) -> dict:
        r = self.conn.execute("select * from study_card where id=?", (kid,)).fetchone()
        if r is None:
            raise NotFound(f"no card {kid!r}")
        return dict(r)

    # ---- progress and events ---------------------------------------------------------------------------------------
    def save_progress(self, cid: str, lesson: str, section_idx: int | None = None, done: bool | None = None, quiz_score: float | None = None) -> None:
        cur = self.conn.execute("select section_idx,done,quiz_score from study_progress where course=? and lesson=?", (cid, lesson)).fetchone()
        si = section_idx if section_idx is not None else (cur["section_idx"] if cur else 0)
        dn = int(done) if done is not None else (cur["done"] if cur else 0)
        qs = quiz_score if quiz_score is not None else (cur["quiz_score"] if cur else None)
        with self.conn:
            self.conn.execute("insert into study_progress(course,lesson,section_idx,done,quiz_score,last_seen) values(?,?,?,?,?,?) "
                              "on conflict(course,lesson) do update set section_idx=excluded.section_idx, done=excluded.done, quiz_score=excluded.quiz_score, last_seen=excluded.last_seen",
                              (cid, lesson, si, dn, qs, _now()))

    def get_progress(self, cid: str) -> dict[str, dict]:
        rows = self.conn.execute("select * from study_progress where course=?", (cid,)).fetchall()
        return {r["lesson"]: {**dict(r), "done": bool(r["done"])} for r in rows}

    def add_event(self, cid: str, lesson: str | None, kind: str, text: str = "") -> None:
        with self.conn:
            self.conn.execute("insert into study_event(course,lesson,kind,text,at) values(?,?,?,?,?)", (cid, lesson, kind, text[:2000], _now()))

    def list_events(self, cid: str, limit: int = 50) -> list[dict]:
        return [dict(r) for r in self.conn.execute("select * from study_event where course=? order by id desc limit ?", (cid, limit))]

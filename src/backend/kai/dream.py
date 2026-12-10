"""Offline DreamState Consolidation Engine (Phase 3 / P32-02).

Performs autonomous cognitive consolidation when the user is idle or overnight:
1. Episodic Replay: Analyzes recent task execution traces, extracting semantic facts & procedural heuristics.
2. Synaptic Pruning: Cleans up obsolete, superseded, or conflicting memory traces.
3. Counterfactual Simulation: Synthesizes proactive 'What If' ideas and pushes them to CardStore.
"""
import contextlib
import datetime
import json
import logging
import re
from dataclasses import dataclass

from . import aio, prompts
from .cards import CardStore
from .entities import norm
from .jsonx import first_json_object
from .memory import _cos, is_fallback_tag
from .memory_cortex import MemoryCortex
from .recall_index import cortex_fts_delete, cortex_fts_insert
from .store import Store, dbcall
from .taint import wrap_untrusted
from .xcall import xcall

log = logging.getLogger("kai.dream")


LESSON_SCHEMA = """
create table if not exists dream_replayed(run_id text primary key, ts text not null);
create table if not exists dream_journal(id integer primary key autoincrement, ts text not null, phase text not null, action text not null, detail text not null default '{}');
create table if not exists dream_reject(a text not null, b text not null, kind text not null, ts text not null, primary key(a, b, kind));
"""
LESSON_CONF_MAX = 0.7


@dataclass
class DreamReport:
    episodes_replayed: int = 0
    facts_extracted: int = 0
    nodes_pruned: int = 0
    simulations_generated: int = 0
    lessons: int = 0
    merged: int = 0
    inferred: int = 0


_DEC = json.JSONDecoder(strict=False)


def _clean_json(text: str) -> dict | list | None:
    """AG-14: the first JSON object or array that decodes (a greedy `{.*}|[.*]` swallowed prose brackets and second values)."""
    t = (text or "").strip()
    for i, ch in enumerate(t):
        if ch not in "{[":
            continue
        try:
            v, _ = _DEC.raw_decode(t, i)
        except ValueError:
            continue
        if isinstance(v, (dict, list)):
            return v
    return None


_TITLES = re.compile(r"\b(mr|mrs|ms|dr|inc|ltd|pvt|the)\b", re.I)


def _clean_norm(s: str) -> str:
    cleaned = _TITLES.sub("", (s or "").lower())
    return re.sub(r"[^a-z0-9]+", "", cleaned)


def _journal(engine_or_store, phase: str, action: str, detail: dict | None = None) -> None:
    if hasattr(engine_or_store, "_journal"):
        return engine_or_store._journal(phase, action, detail)
    now = datetime.datetime.now(datetime.UTC).isoformat()
    st = getattr(engine_or_store, "st", engine_or_store)
    with st.conn:
        st.conn.execute(
            "insert into dream_journal(ts, phase, action, detail) values (?, ?, ?, ?)",
            (now, phase, action, json.dumps(detail or {})),
        )


def reject(engine_or_store, a: str, b: str, kind: str) -> None:
    if hasattr(engine_or_store, "reject"):
        return engine_or_store.reject(a, b, kind)
    u, v = (str(a), str(b)) if str(a) <= str(b) else (str(b), str(a))
    now = datetime.datetime.now(datetime.UTC).isoformat()
    st = getattr(engine_or_store, "st", engine_or_store)
    with st.conn:
        st.conn.execute(
            "insert or replace into dream_reject(a, b, kind, ts) values (?, ?, ?, ?)",
            (u, v, kind, now),
        )


def _rejected(engine_or_store, a: str, b: str, kind: str, days: int = 30) -> bool:
    if hasattr(engine_or_store, "_rejected"):
        return engine_or_store._rejected(a, b, kind, days=days)
    u, v = (str(a), str(b)) if str(a) <= str(b) else (str(b), str(a))
    st = getattr(engine_or_store, "st", engine_or_store)
    row = st.conn.execute(
        "select ts from dream_reject where a = ? and b = ? and kind = ?",
        (u, v, kind),
    ).fetchone()
    if not row:
        return False
    try:
        ts_str = row["ts"] if isinstance(row, dict) else row[0]
        ts = datetime.datetime.fromisoformat(ts_str)
        age_sec = (datetime.datetime.now(datetime.UTC) - ts).total_seconds()
        return age_sec <= days * 86400
    except Exception:
        return True


class DreamEngine:
    def __init__(self, store: Store, cortex: MemoryCortex, llm, cards: CardStore | None = None, audit=None, lesson_llm=None, embed=None):
        self.st = store
        self.lesson_llm = lesson_llm   # H1 (Claude) `ask(kind, prompt) -> text` for failure lessons; falls back to `llm`
        self.st.conn.executescript(LESSON_SCHEMA)
        self.cortex = cortex
        self.llm = llm
        self.cards = cards
        self.audit = audit
        self.embed = embed

    @dbcall
    def merge_entities(self, embed=None, max_merges: int = 20) -> int:
        has_table = self.st.conn.execute("select 1 from sqlite_master where type='table' and name='cortex_entity'").fetchone() is not None
        if not has_table:
            return 0

        emb_fn = embed or self.embed
        rows = self.st.conn.execute("select id, name, norm, type from cortex_entity order by id").fetchall()
        entities = []
        for r in rows:
            d = dict(r)
            alias_rows = self.st.conn.execute("select alias from cortex_entity_alias where entity_id=?", (d["id"],)).fetchall()
            d["aliases"] = [a["alias"] if isinstance(a, dict) else a[0] for a in alias_rows]
            entities.append(d)

        merged_count = 0
        merged_ids: set[int] = set()

        for i in range(len(entities)):
            if merged_count >= max_merges:
                break
            e1 = entities[i]
            if e1["id"] in merged_ids:
                continue
            for j in range(i + 1, len(entities)):
                if merged_count >= max_merges:
                    break
                e2 = entities[j]
                if e2["id"] in merged_ids:
                    continue
                # Candidates (same type only)
                if e1["type"] != e2["type"]:
                    continue

                # Skip pairs in dream_reject(kind="merge") younger than 30 days
                if (self._rejected(str(e1["id"]), str(e2["id"]), "merge", days=30) or
                    self._rejected(f"entity:{e1['id']}", f"entity:{e2['id']}", "merge", days=30)):
                    continue

                matched = False

                # 1. equal norm after stripping punctuation and words mr mrs ms dr inc ltd pvt the
                c_norm1 = _clean_norm(e1["name"])
                c_norm2 = _clean_norm(e2["name"])
                if c_norm1 and c_norm1 == c_norm2:
                    matched = True

                # 2. an alias of one equals the name/alias of the other
                if not matched:
                    set1 = {norm(e1["name"]), e1["norm"], *(norm(a) for a in e1["aliases"])}
                    set2 = {norm(e2["name"]), e2["norm"], *(norm(a) for a in e2["aliases"])}
                    if c_norm1:
                        set1.add(c_norm1)
                    if c_norm2:
                        set2.add(c_norm2)
                    for a in e1["aliases"]:
                        if ca := _clean_norm(a):
                            set1.add(ca)
                    for a in e2["aliases"]:
                        if ca := _clean_norm(a):
                            set2.add(ca)
                    aliases1 = {norm(a) for a in e1["aliases"]} | {_clean_norm(a) for a in e1["aliases"] if _clean_norm(a)}
                    aliases2 = {norm(a) for a in e2["aliases"]} | {_clean_norm(a) for a in e2["aliases"] if _clean_norm(a)}
                    if (aliases1 & set2) or (aliases2 & set1):
                        matched = True

                # 3. cosine >= 0.93 between embeddings of name + " " + " ".join(aliases) (only when embed is real, not fallback)
                if not matched and emb_fn is not None:
                    with contextlib.suppress(Exception):
                        res1 = emb_fn(f"{e1['name']} {' '.join(e1['aliases'])}".strip())
                        res2 = emb_fn(f"{e2['name']} {' '.join(e2['aliases'])}".strip())
                        tag1, vec1 = (res1 if isinstance(res1, tuple) and len(res1) == 2 else ("real", res1))
                        tag2, vec2 = (res2 if isinstance(res2, tuple) and len(res2) == 2 else ("real", res2))
                        if not is_fallback_tag(tag1) and not is_fallback_tag(tag2) and vec1 and vec2:
                            if _cos(vec1, vec2) >= 0.93:
                                matched = True

                if not matched:
                    continue

                # Winner = lower id
                A, B = (e1, e2) if e1["id"] < e2["id"] else (e2, e1)

                with self.st.conn:
                    # Move aliases
                    self.st.conn.execute("update or ignore cortex_entity_alias set entity_id=? where entity_id=?", (A["id"], B["id"]))
                    self.st.conn.execute("delete from cortex_entity_alias where entity_id=?", (B["id"],))
                    self.st.conn.execute("insert or ignore into cortex_entity_alias(alias, entity_id) values(?, ?)", (B["norm"], A["id"]))
                    if norm(B["name"]) != B["norm"]:
                        self.st.conn.execute("insert or ignore into cortex_entity_alias(alias, entity_id) values(?, ?)", (norm(B["name"]), A["id"]))

                    # Move episode_entity links if table exists
                    has_ep = self.st.conn.execute("select 1 from sqlite_master where type='table' and name='episode_entity'").fetchone() is not None
                    if has_ep:
                        self.st.conn.execute("update or ignore episode_entity set entity_id=? where entity_id=?", (A["id"], B["id"]))
                        self.st.conn.execute("delete from episode_entity where entity_id=?", (B["id"],))

                    # Active cortex_memory rows: set subject=A.name where norm(subject)==B.norm, same for object
                    # and re-index those rows in cortex_fts (PH-18 helper)
                    rewritten_ids = []
                    has_cortex_mem = self.st.conn.execute("select 1 from sqlite_master where type='table' and name='cortex_memory'").fetchone() is not None
                    has_cortex_fts = self.st.conn.execute("select 1 from sqlite_master where type='table' and name='cortex_fts'").fetchone() is not None
                    if has_cortex_mem:
                        rows = self.st.conn.execute("select id, subject, predicate, object from cortex_memory where deprecated_at is null").fetchall()
                        for r in rows:
                            s, p, o = r["subject"], r["predicate"], r["object"]
                            new_s = A["name"] if norm(s) == B["norm"] else s
                            new_o = A["name"] if norm(o) == B["norm"] else o
                            if new_s != s or new_o != o:
                                if has_cortex_fts:
                                    cortex_fts_delete(self.st.conn, r["id"], s, p, o)
                                self.st.conn.execute("update cortex_memory set subject=?, object=? where id=?", (new_s, new_o, r["id"]))
                                if has_cortex_fts:
                                    cortex_fts_insert(self.st.conn, r["id"], new_s, p, new_o)
                                rewritten_ids.append(r["id"])

                    # Delete B from cortex_entity
                    self.st.conn.execute("delete from cortex_entity where id=?", (B["id"],))

                    # Journal
                    self._journal("merge", "merge_entities", {
                        "winner": A["id"],
                        "merged": {"id": B["id"], "name": B["name"], "norm": B["norm"], "type": B["type"], "aliases": B["aliases"]},
                        "rewritten_ids": rewritten_ids,
                    })

                merged_ids.add(B["id"])
                merged_ids.add(A["id"])
                merged_count += 1
                break

        return merged_count

    async def infer_relations(self, max_pairs: int = 10) -> int:
        has_ep = self.st.conn.execute("select 1 from sqlite_master where type='table' and name='episode_entity'").fetchone() is not None
        has_cortex_mem = self.st.conn.execute("select 1 from sqlite_master where type='table' and name='cortex_memory'").fetchone() is not None
        if not has_ep or not has_cortex_mem:
            return 0

        pairs = self.st.conn.execute(
            """select a.entity_id as aid, b.entity_id as bid, count(*) as n
               from episode_entity a
               join episode_entity b on a.episode_id=b.episode_id and a.entity_id<b.entity_id
               group by 1,2 having n>=2 order by n desc limit 50"""
        ).fetchall()

        stored = 0
        pred_pattern = re.compile(r"^[a-z][a-z0-9_]{1,40}$")

        for r in pairs:
            if stored >= max_pairs:
                break
            aid, bid = r["aid"], r["bid"]

            # Entity info
            ea = self.st.conn.execute("select id, name, type from cortex_entity where id=?", (aid,)).fetchone()
            eb = self.st.conn.execute("select id, name, type from cortex_entity where id=?", (bid,)).fetchone()
            if not ea or not eb:
                continue

            a_name, a_type = ea["name"], ea["type"]
            b_name, b_type = eb["name"], eb["type"]

            # Skip when an active semantic triple already links their names (either direction)
            linked = self.st.conn.execute(
                """select 1 from cortex_memory where kind='semantic' and deprecated_at is null
                   and ((subject=? and object=?) or (subject=? and object=?)) limit 1""",
                (a_name, b_name, b_name, a_name),
            ).fetchone()
            if linked:
                continue

            # Skip when rejected (kind="infer")
            if (self._rejected(str(aid), str(bid), "infer", days=30) or
                self._rejected(f"entity:{aid}", f"entity:{bid}", "infer", days=30)):
                continue

            # Excerpts (up to 3 episode summaries, 300 chars each, wrapped with taint.wrap_untrusted)
            ep_rows = self.st.conn.execute(
                """select distinct coalesce(m.object, m.context, m.subject, '') as summary
                   from episode_entity ea
                   join episode_entity eb on ea.episode_id=eb.episode_id
                   left join cortex_memory m on m.id=ea.episode_id
                   where ea.entity_id=? and eb.entity_id=? limit 3""",
                (aid, bid),
            ).fetchall()

            excerpts_list = [wrap_untrusted("episode", str(row["summary"] or "").strip()[:300]) for row in ep_rows if row["summary"]]
            excerpts_str = "\n".join(excerpts_list) or "No episode details available."

            prompt = prompts.get("dream_infer_relation", a=a_name, a_type=a_type, b=b_name, b_type=b_type, excerpts=excerpts_str)
            try:
                raw = await xcall(self.llm, "dream_infer_relation", prompt)
            except Exception as e:
                log.warning("dream_infer_relation LLM call failed for %s - %s: %s", a_name, b_name, e)
                continue

            raw_text = getattr(raw, "text", raw)
            d = first_json_object(str(raw_text or ""))
            if not isinstance(d, dict):
                continue

            pred_val = d.get("predicate")
            if pred_val is None or str(pred_val).strip().lower() in ("null", "none", ""):
                self.reject(str(aid), str(bid), "infer")
                continue

            pred = str(pred_val).strip().lower()
            try:
                conf = float(d.get("confidence", 0.0) or 0.0)
            except (ValueError, TypeError):
                conf = 0.0

            if pred_pattern.match(pred) and conf >= 0.7:
                capped_conf = min(conf, 0.6)
                mid = await aio.run_blocking(
                    self.cortex.remember_semantic,
                    a_name,
                    pred,
                    b_name,
                    context="dream:infer",
                    confidence=capped_conf,
                )
                self._journal("infer", "infer_relations", {
                    "a": aid,
                    "b": bid,
                    "predicate": pred,
                    "confidence": capped_conf,
                    "triple_id": mid,
                })
                stored += 1
            else:
                self.reject(str(aid), str(bid), "infer")

        return stored

    @dbcall
    def _journal(self, phase: str, action: str, detail: dict | None = None) -> None:
        now = datetime.datetime.now(datetime.UTC).isoformat()
        with self.st.conn:
            self.st.conn.execute(
                "insert into dream_journal(ts, phase, action, detail) values (?, ?, ?, ?)",
                (now, phase, action, json.dumps(detail or {})),
            )

    @dbcall
    def journal(self, limit: int = 20) -> list[dict]:
        rows = self.st.conn.execute(
            "select id, ts, phase, action, detail from dream_journal order by id desc limit ?",
            (limit,),
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            with contextlib.suppress(Exception):
                d["detail"] = json.loads(d.get("detail") or "{}")
            out.append(d)
        return out

    @dbcall
    def reject(self, a: str, b: str, kind: str) -> None:
        u, v = (str(a), str(b)) if str(a) <= str(b) else (str(b), str(a))
        now = datetime.datetime.now(datetime.UTC).isoformat()
        with self.st.conn:
            self.st.conn.execute(
                "insert or replace into dream_reject(a, b, kind, ts) values (?, ?, ?, ?)",
                (u, v, kind, now),
            )

    @dbcall
    def _rejected(self, a: str, b: str, kind: str, days: int = 30) -> bool:
        u, v = (str(a), str(b)) if str(a) <= str(b) else (str(b), str(a))
        row = self.st.conn.execute(
            "select ts from dream_reject where a = ? and b = ? and kind = ?",
            (u, v, kind),
        ).fetchone()
        if not row:
            return False
        try:
            ts_str = row["ts"] if isinstance(row, dict) else row[0]
            ts = datetime.datetime.fromisoformat(ts_str)
            age_sec = (datetime.datetime.now(datetime.UTC) - ts).total_seconds()
            return age_sec <= days * 86400
        except Exception:
            return True

    def _recent_done(self, limit: int):
        return self.st.conn.execute(
            """SELECT id, message, result FROM task
               WHERE status = 'Done' AND result IS NOT NULL
               ORDER BY id DESC LIMIT ?""",
            (limit,)
        ).fetchall()

    def _save_episode(self, tid: int, msg: str, res: str, data: dict) -> int:
        """Persist what one replayed episode taught us; returns the number of semantic facts stored."""
        facts_count = 0
        self.cortex.remember_episodic(f"task:{tid}", msg[:120], res[:300])
        for f in data.get("facts", []):
            if isinstance(f, dict) and "subject" in f and "predicate" in f and "object" in f:
                self.cortex.remember_semantic(
                    subject=str(f["subject"]).strip(),
                    predicate=str(f["predicate"]).strip(),
                    obj=str(f["object"]).strip(),
                    context=f"consolidated from task #{tid}",
                    exclusive=f.get("exclusive", False)
                )
                facts_count += 1
        for p in data.get("procedures", []):
            if isinstance(p, dict) and "tool" in p and "action" in p:
                self.cortex.remember_procedural(
                    tool_or_skill=str(p["tool"]).strip(),
                    condition=str(p.get("condition", "general")).strip(),
                    action=str(p["action"]).strip(),
                    outcome=str(p.get("outcome", "success")).strip()
                )
        return facts_count

    async def replay_episodes(self, limit: int = 10) -> tuple[int, int]:
        """Replay recent completed tasks, extracting semantic facts and procedural patterns. Each LLM call is awaited
        (sync `llm` callables run off-loop); cancellation stops between episodes."""
        rows = await aio.run_blocking(self._recent_done, limit)
        replayed = 0
        facts_count = 0

        for r in rows:
            tid, msg, res = r["id"], r["message"], r["result"]
            traces = await aio.run_blocking(self.st.get_trace, tid)
            trace_summary = "\n".join(
                f"- {t['agent']}: action={t['action'] or ''} obs={t['observation'] or ''}"
                for t in traces[-8:]
            )

            prompt = (
                f"Analyze this completed task execution:\n"
                f"Task #{tid}: {msg}\n"
                f"Result: {res}\n"
                f"Traces:\n{trace_summary}\n\n"
                f"Extract structured knowledge as JSON:\n"
                f"{{\n"
                f'  "facts": [{{"subject": "...", "predicate": "...", "object": "...", "exclusive": true|false}}],\n'
                f'  "procedures": [{{"tool": "...", "condition": "...", "action": "...", "outcome": "..."}}]\n'
                f"}}"
            )

            try:
                raw = await xcall(self.llm, "dream_consolidate", prompt)
            except Exception as e:  # noqa: BLE001 - one bad episode never aborts the pass
                log.warning("dream_consolidate LLM call failed for task #%s: %s", tid, e)
                continue

            data = _clean_json(raw)
            if not isinstance(data, dict):
                continue
            facts_count += await aio.run_blocking(self._save_episode, tid, msg, res, data)
            replayed += 1

        return replayed, facts_count

    # ------------------------------------------------------------------ failure replay (DB-L3)
    @dbcall
    def _failed_runs(self, limit: int):
        fb = ""
        if self.st.conn.execute("select 1 from sqlite_master where name='brain_feedback'").fetchone():
            fb = " or id in (select ref from brain_feedback where target='run' and signal in ('down','wrong'))"
        return [dict(r) for r in self.st.conn.execute(
            "select id, kind, goal, status, reason, final, history from agent_run where id not in (select run_id from dream_replayed) "
            # AG-3: `stalled` carries the loop guard's detail in `reason`; legacy rows may still say interrupted_*/failed
            f"and (status in ('error','stalled','max_steps','failed') or status like 'interrupted_%'{fb}) "
            "order by created desc limit ?", (limit,))]

    @dbcall
    def _run_notes(self, rid: str) -> list[str]:
        if not self.st.conn.execute("select 1 from sqlite_master where name='brain_feedback'").fetchone():
            return []
        return [r["note"] for r in self.st.conn.execute(
            "select note from brain_feedback where target='run' and ref=? and note<>'' order by id", (rid,))]

    @dbcall
    def _save_lessons(self, rid: str, lessons: list) -> int:
        n = 0
        for ls in lessons:
            if not isinstance(ls, dict) or not ls.get("action"):
                continue
            conf = min(LESSON_CONF_MAX, float(ls.get("confidence", LESSON_CONF_MAX) or LESSON_CONF_MAX))
            self.cortex.remember_procedural(str(ls.get("tool") or "general").strip()[:60], str(ls.get("condition") or "general").strip()[:120],
                                            str(ls["action"]).strip()[:300], f"lesson:{rid}", confidence=conf)
            n += 1
        with self.st.conn:
            self.st.conn.execute("insert or ignore into dream_replayed(run_id, ts) values(?,?)", (rid, datetime.datetime.now(datetime.UTC).isoformat()))
        return n

    async def replay_failures(self, limit: int = 5) -> int:
        """Failed runs and runs the user marked down/wrong -> 'avoid X when Y' procedural lessons (confidence <= 0.7,
        context `lesson:<run>`, reviewable via `lessons()`/`reject_lesson`). Each run is replayed once. Returns lessons stored."""
        ask = self.lesson_llm or self.llm
        if ask is None:
            return 0
        stored = 0
        for r in await aio.run_blocking(self._failed_runs, limit):
            notes = await aio.run_blocking(self._run_notes, r["id"])
            tail = "\n".join(str(x)[:200] for x in json.loads(r["history"] or "[]")[-8:])
            why = f" ({r['reason'][:200]})" if r.get("reason") else ""
            prompt = (f"A run did not go well. Kind: {r['kind']}. Goal: {r['goal']}\nStatus: {r['status']}{why}\nResult: {(r['final'] or '')[:400]}\n"
                      f"User feedback: {'; '.join(notes) or 'none'}\nLast steps:\n{tail}\n\n"
                      'Write up to 2 short rules for next time as JSON: {"lessons": [{"tool": "...", "condition": "...", "action": "avoid X when Y"}]}')
            try:
                data = _clean_json(await xcall(ask, "dream_lesson", prompt))
            except Exception as e:  # noqa: BLE001 - one bad run never aborts the pass (and is retried next night)
                log.warning("dream_lesson failed for run %s: %s", r["id"], e)
                continue
            if not isinstance(data, dict):
                continue
            stored += await aio.run_blocking(self._save_lessons, r["id"], data.get("lessons", []))
        return stored

    @dbcall
    def lessons(self) -> list[dict]:
        return [dict(r) for r in self.st.conn.execute(
            "select * from cortex_memory where kind='procedural' and context like 'lesson:%' and deprecated_at is null order by id desc")]

    @dbcall
    def reject_lesson(self, lid: int) -> bool:
        with self.st.conn:
            c = self.st.conn.execute("update cortex_memory set deprecated_at=? where id=? and context like 'lesson:%' and deprecated_at is null",
                                     (datetime.datetime.now(datetime.UTC).isoformat(), lid))
        return c.rowcount > 0

    @dbcall
    def synaptic_pruning(self, purge_superseded: bool = True, keep_days: int = 90) -> int:
        """Prune superseded nodes once they are older than `keep_days` - recent ones stay so `Brain.history` can show how a
        belief changed (DB-G4)."""
        pruned = 0
        cutoff = (datetime.datetime.now(datetime.UTC) - datetime.timedelta(days=keep_days)).isoformat()
        with self.st.conn:
            if purge_superseded:
                cur = self.st.conn.execute("DELETE FROM cortex_memory WHERE superseded_by IS NOT NULL AND created_at < ?", (cutoff,))
                pruned += cur.rowcount
        return pruned

    async def counterfactual_raw(self, day: str | None = None) -> list[dict]:
        """Return raw proposal dicts from counterfactual simulation without pushing to CardStore.
        Returns [] when the cortex graph is empty or the LLM call fails (PC-18)."""
        graph = await aio.run_blocking(self.cortex.active_semantic_graph)
        if not graph:
            return []

        graph_summary = "\n".join(f"- {g['subject']} {g['predicate']} {g['object']}" for g in graph[:15])

        prompt = (
            f"Review this current system knowledge graph:\n"
            f"{graph_summary}\n\n"
            f"Think creatively about potential optimizations, upcoming tasks, or workflow improvements.\n"
            f"Propose 1 or 2 high-impact counterfactual hypotheses or suggestions as JSON:\n"
            f"{{\n"
            f'  "proposals": [\n'
            f'    {{"title": "...", "hypothesis": "...", "impact": "..."}}\n'
            f"  ]\n"
            f"}}"
        )

        try:
            raw = await xcall(self.llm, "dream_counterfactual", prompt)
            data = _clean_json(raw)
        except Exception as e:  # noqa: BLE001 - simulation is optional
            log.warning("dream_counterfactual simulation failed: %s", e)
            return []

        if not isinstance(data, dict):
            return []

        return [p for p in data.get("proposals", []) if isinstance(p, dict) and "title" in p]

    async def counterfactual_simulation(self, day: str | None = None) -> int:
        """Run hypothetical simulations based on active knowledge and synthesize proactive idea cards."""
        if self.cards is None:
            return 0

        target_day = day or datetime.date.today().isoformat()
        proposals = await self.counterfactual_raw(day=day)
        created = 0

        for i, prop in enumerate(proposals):
            title = prop["title"].strip()
            hyp = prop.get("hypothesis", "").strip()
            imp = prop.get("impact", "").strip()
            body = f"{hyp}\n\n**Expected Impact:** {imp}" if imp else hyp

            uid = f"dream:{target_day}:{i + 1}"
            await aio.run_blocking(
                self.cards.upsert,
                uid=uid,
                day=target_day,
                kind="idea",
                category="cognitive",
                title=f"💭 {title}",
                body=body,
            )
            created += 1

        return created

    @aio.dual  # scheduler jobs registered by services.py may still be plain lambdas calling us from a thread
    async def dream(self, day: str | None = None) -> DreamReport:
        """Execute full offline consolidation pass. Cancellation aborts between steps."""
        target_day = day or datetime.date.today().isoformat()
        log.info("Starting DreamState consolidation for %s...", target_day)

        replayed, facts = await self.replay_episodes()
        pruned = await aio.run_blocking(self.synaptic_pruning)
        simulations = await self.counterfactual_simulation(target_day)
        try:
            lessons = await self.replay_failures()
        except Exception:  # noqa: BLE001 - optional pass
            log.warning("dream: failure replay failed", exc_info=True)
            lessons = 0

        try:
            merged = await aio.run_blocking(self.merge_entities)
        except Exception:  # noqa: BLE001 - optional pass
            log.warning("dream: entity merge failed", exc_info=True)
            merged = 0

        try:
            inferred = await self.infer_relations()
        except Exception:  # noqa: BLE001 - optional pass
            log.warning("dream: relation inference failed", exc_info=True)
            inferred = 0

        report = DreamReport(
            episodes_replayed=replayed,
            facts_extracted=facts,
            nodes_pruned=pruned,
            simulations_generated=simulations,
            lessons=lessons,
            merged=merged,
            inferred=inferred,
        )

        if self.audit:
            self.audit.record(
                "scheduler",
                "dream_consolidation",
                target=target_day,
                meta={
                    "replayed": replayed,
                    "facts": facts,
                    "pruned": pruned,
                    "simulations": simulations,
                    "lessons": lessons,
                    "merged": merged,
                    "inferred": inferred,
                },
            )

        log.info("DreamState consolidation complete: %s", report)
        return report

"""Unified recall (DB-M2): one query over the user-fact store (`MemoryStore`) and the structured cortex
(`MemoryCortex`). Near-duplicates (cos >= DEDUPE_COS) collapse to the higher-scored row; superseded cortex facts never
appear (the cortex returns only active rows). Cortex rows have no stored vectors, so they are embedded lazily and cached
by (tag, text)."""
import datetime
import json
import math

from . import aio, memory_gate
from .entities import norm
from .memory import _cos, is_fallback_tag
from .recall_index import VectorCache, bm25_hits, fts_query
from .store import dbcall, ensure_column

DEDUPE_COS = 0.9
MIN_SIM = 0.15
GRAPH_MAX = 40
GRAPH_HOP_CAP = 60        # AG-18: at most this many triples join the graph per hop (selected in SQL, best confidence first)
GRAPH_FRONTIER_CAP = 200  # bound on the entity keys one hop query carries
MAX_HOPS = 2
SEMANTIC_FLOOR = "recall.semantic_floor"   # AG-19: setting; on (default) = a paraphrase is also scored by its meaning alone
_STRUCTURAL = {"alias_of"}
CORTEX_CANDIDATES = 300

HALF_LIFE_DAYS = {"preference": 365, "fact": 180, "habit": 120, "goal": 60, "episodic": 30, "semantic": 180, "procedural": 120}
USE_BONUS_CAP = 0.3


def _age_days(ts, now):
    try:
        t = datetime.datetime.fromisoformat(ts)
        return max(0.0, (now - (t if t.tzinfo else t.replace(tzinfo=datetime.UTC))).total_seconds() / 86400)
    except (TypeError, ValueError):
        return 0.0



def _blend(cos: float, bm25: float, floor: bool) -> float:
    """Meaning match and word match as one number; the floor keeps a pure-meaning match from being capped by the word part."""
    comb = 0.65 * cos + 0.35 * bm25
    return max(cos, comb) if floor else comb


LEXICAL_RANK_BONUS = 0.4   # added to the ORDER (never the gate): an exact name or rare term still ranks first with a noisy embedder

class Brain:
    def __init__(self, memory, cortex, embed=None, entities=None):
        self.memory, self.cortex, self.embed = memory, cortex, embed or memory.embed
        self.entities = entities   # PD-31 EntityStore: lets recall follow the graph from entities named in the query
        self._cache: dict[tuple, list[float]] = {}
        self._vcache = VectorCache()
        self._norm_ready = False   # AG-18: cortex_memory.subj_norm/obj_norm columns + indexes exist

    def _semantic_floor(self) -> bool:
        """AG-19: max(cos, 0.65*cos + 0.35*bm25) before the gate - a memory with no word in common with the question is no longer
        capped at 0.65 x its meaning match. Off with the setting recall.semantic_floor = false; never with fallback vectors."""
        try:
            on = self.memory.st.get_setting(SEMANTIC_FLOOR, True)
        except AttributeError:   # a stand-in store without settings
            on = True
        return on not in (False, 0, "0", "false", "off") and not self._degraded()

    def _cortex_vec(self, r, tag):
        key = (tag, r["id"])
        if key in self._cache:
            return self._cache[key]
        if r.get("emb_tag") == tag and r.get("emb"):
            v = json.loads(r["emb"])
            self._cache[key] = v
            return v
        text = f"{r['subject']} {r['predicate']} {r['object']}".replace("_", " ")
        t, v = self.embed(text)
        if not is_fallback_tag(t) or not r.get("emb") or is_fallback_tag(r.get("emb_tag")):
            with self.cortex.st.conn:
                self.cortex.st.conn.execute("update cortex_memory set emb=?, emb_tag=? where id=?", (json.dumps(v), t, r["id"]))
        if len(self._cache) > 5000:
            self._cache.clear()
        self._cache[(t, r["id"])] = v
        return v

    def _vec(self, text, tag):
        key = (tag, text)
        if key not in self._cache:
            if len(self._cache) > 5000:
                self._cache.clear()
            t, v = self.embed(text)
            self._cache[(t, text)] = v
            if t != tag:  # embedder switched tag mid-call (fallback): compare only like with like
                return v
        return self._cache[key]

    def half_life(self, kind) -> float:
        """Days; per-kind default, overridable with the setting `brain.half_life.{kind}`."""
        try:
            return max(1.0, float(self.memory.st.get_setting(f"brain.half_life.{kind}", HALF_LIFE_DAYS.get(kind, 180))))
        except (TypeError, ValueError):
            return float(HALF_LIFE_DAYS.get(kind, 180))

    def _weight(self, kind, ts, uses=0, pinned=False, now=None):
        """DB-M4: recency decay x (1 + use bonus). Pinned memories never decay."""
        bonus = min(USE_BONUS_CAP, 0.05 * math.log1p(uses or 0))
        if pinned:
            return 1.0 + bonus
        return 0.5 ** (_age_days(ts, now or datetime.datetime.now(datetime.UTC)) / self.half_life(kind)) * (1.0 + bonus)

    @dbcall
    def _cortex_rows(self):
        rows = self.cortex.st.conn.execute(
            "select * from cortex_memory where deprecated_at is null order by id desc limit ?", (CORTEX_CANDIDATES,)).fetchall()
        return [dict(r) for r in rows]

    def _load_memory_vectors(self, conn, tag):
        rows = conn.execute("select id, text, kind, emb, emb_tag from memory where deleted = 0 order by id").fetchall()
        out = []
        for r in rows:
            rd = dict(r)
            v = self.memory._vec(rd, tag)
            out.append((rd["id"], v))
        return out

    def _load_cortex_vectors(self, conn, tag):
        rows = conn.execute("select id, kind, subject, predicate, object, context, emb, emb_tag from cortex_memory where deprecated_at is null order by id").fetchall()
        out = []
        for r in rows:
            rd = dict(r)
            if str(rd.get("context") or "").startswith("mem:"):
                continue
            v = self._cortex_vec(rd, tag)
            out.append((rd["id"], v))
        return out

    def recall(self, query, k=5, kinds=None, min_sim=MIN_SIM, hops=0, _ids=False, _q: tuple[str, list[float]] | None = None, reinforce=True) -> list[dict]:
        """-> [{text, source: 'memory'|'cortex', kind, score, ts}], best first, at most k."""
        if k <= 0:
            return []
        kinds = {kinds} if isinstance(kinds, str) else (set(kinds) if kinds else None)
        tag, q = _q if _q is not None else self.embed(query)

        # Candidates from VectorCache (top 50 by cosine) and FTS5 BM25 (top 50)
        vec_mem = self._vcache.top_k(self.memory.st.conn, "memory", tag, q, self._load_memory_vectors, k=50)
        vec_cx = self._vcache.top_k(self.cortex.st.conn, "cortex", tag, q, self._load_cortex_vectors, k=50)

        q_fts = fts_query(query)
        lex_mem = bm25_hits(self.memory.st.conn, "memory_fts", q_fts, limit=50) if q_fts else {}
        lex_cx = bm25_hits(self.cortex.st.conn, "cortex_fts", q_fts, limit=50) if q_fts else {}

        mem_ids = set(vec_mem.keys()) | set(lex_mem.keys())
        cx_ids = set(vec_cx.keys()) | set(lex_cx.keys())
        floor = self._semantic_floor()

        cands = []
        if mem_ids:
            ph = ",".join("?" * len(mem_ids))
            rows = self.memory.st.conn.execute(f"select * from memory where id in ({ph}) and deleted=0", list(mem_ids)).fetchall()
            for m in rows:
                m = dict(m)
                if kinds and m["kind"] not in kinds:
                    continue
                mid = m["id"]
                v = self.memory._vec(m, tag)
                cos = vec_mem[mid] if mid in vec_mem else _cos(q, v)
                bm25_norm = lex_mem.get(mid, 0.0)
                comb = _blend(cos, bm25_norm, floor)
                score = comb * m["confidence"] * self._weight(m["kind"], m["last_used"] or m["updated_at"], m["use_count"], m["pinned"])
                cands.append({
                    "text": m["text"], "source": "memory", "kind": m["kind"], "ts": m["updated_at"],
                    "score": score, "_rank": score + LEXICAL_RANK_BONUS * bm25_norm * m["confidence"], "id": mid, "_v": v, "_id": mid,
                })

        if cx_ids:
            ph = ",".join("?" * len(cx_ids))
            rows = self.cortex.st.conn.execute(f"select * from cortex_memory where id in ({ph}) and deprecated_at is null", list(cx_ids)).fetchall()
            for r in rows:
                r = dict(r)
                if (kinds and r["kind"] not in kinds) or str(r.get("context") or "").startswith("mem:"):
                    continue
                cid = r["id"]
                v = self._cortex_vec(r, tag)
                cos = vec_cx[cid] if cid in vec_cx else _cos(q, v)
                bm25_norm = lex_cx.get(cid, 0.0)
                comb = _blend(cos, bm25_norm, floor)
                score = comb * r["confidence"] * self._weight(r["kind"], r["created_at"])
                text = f"{r['subject']} {r['predicate']} {r['object']}".replace("_", " ")
                cands.append({
                    "text": text, "source": "cortex", "kind": r["kind"], "ts": r["created_at"],
                    "score": score, "_rank": score + LEXICAL_RANK_BONUS * bm25_norm * r["confidence"], "id": cid, "_v": v,
                })

        cands = sorted((c for c in cands if c["score"] >= min_sim), key=lambda c: -c["_rank"])
        out = []
        for c in cands:
            if any(_cos(c["_v"], o["_v"]) >= DEDUPE_COS for o in out):
                continue
            out.append(c)
            if len(out) == k:
                break

        if reinforce:
            used = [o["_id"] for o in out if o["source"] == "memory"]
            if used:
                self.memory.touch(used)

        keys = ("text", "source", "kind", "score", "ts", "id") if _ids else ("text", "source", "kind", "score", "ts")
        got = [{x: o.get(x) for x in keys} for o in out]
        if hops and self.entities is not None:
            seen = {g["text"] for g in got}
            got += [g for g in self._expand(query, q, tag, min(hops, MAX_HOPS)) if g["text"] not in seen]
        return got

    @dbcall
    def _expand(self, query, q, tag, hops) -> list[dict]:
        """DB-G3: triples touching the entities the query names, then touching what those reach (bounded, deterministic).
        score = sim x conf x recency / (1 + hop); connected triples keep a floor so a 1-hop fact is never lost for wording."""
        seeds = {a["alias"] for h in self.entities.link(query, embed=self.embed, k=5) for a in
                 self.entities.st.conn.execute("select alias from cortex_entity_alias where entity_id=?", (h["id"],))}
        if not seeds:
            return []
        self._ensure_norm()
        conn = self.cortex.st.conn
        frontier, used, out = set(seeds), set(), []
        for hop in range(1, hops + 1):
            keys = sorted(frontier)[:GRAPH_FRONTIER_CAP]
            ph = ",".join("?" * len(keys))
            rows = conn.execute(   # AG-18: only the triples touching this hop's frontier, best confidence first, capped
                f"select * from cortex_memory where kind = 'semantic' and deprecated_at is null "  # noqa: S608 - placeholders only
                f"and (subj_norm in ({ph}) or obj_norm in ({ph})) order by confidence desc, id desc limit ?",
                [*keys, *keys, GRAPH_HOP_CAP + len(used)]).fetchall()
            nxt, took = set(), 0
            for raw in rows:
                r = dict(raw)
                if r["id"] in used or str(r["context"] or "").startswith("mem:") or r["predicate"] in _STRUCTURAL:
                    continue
                if took >= GRAPH_HOP_CAP:
                    break
                took += 1
                used.add(r["id"])
                nxt |= {r["subj_norm"], r["obj_norm"]}
                text = f"{r['subject']} {r['predicate']} {r['object']}".replace("_", " ")
                v = self._cortex_vec(r, tag)
                sim = _cos(q, v)
                sc = (0.3 + 0.7 * sim) * r["confidence"] * self._weight(r["kind"], r["created_at"]) / (1 + hop)
                out.append({"text": text, "source": "graph", "kind": "semantic", "score": sc, "ts": r["created_at"], "hop": hop})
            if not nxt - frontier:
                break
            frontier |= nxt
        return sorted(out, key=lambda o: (-o["score"], o["text"]))[:GRAPH_MAX]

    def _ensure_norm(self) -> None:
        """AG-18: normalised subject/object columns (the same entities.norm the aliases use) with indexes, so a hop selects only
        the triples touching its frontier in SQL. Rows written since the last call are filled here; a trigger clears the pair
        when a subject/object is rewritten (entity merge), so it is filled again on the next recall."""
        conn = self.cortex.st.conn
        if not self._norm_ready:
            ensure_column(conn, "cortex_memory", "subj_norm", "text")
            ensure_column(conn, "cortex_memory", "obj_norm", "text")
            with conn:
                conn.execute("create index if not exists cortex_subj_norm on cortex_memory(subj_norm)")
                conn.execute("create index if not exists cortex_obj_norm on cortex_memory(obj_norm)")
                conn.execute("create trigger if not exists cortex_norm_reset after update of subject, object on cortex_memory "
                             "begin update cortex_memory set subj_norm=null, obj_norm=null where id=new.id; end")
            self._norm_ready = True
        todo = conn.execute("select id, subject, object from cortex_memory where subj_norm is null or obj_norm is null").fetchall()
        if todo:
            with conn:
                conn.executemany("update cortex_memory set subj_norm=?, obj_norm=? where id=?",
                                 [(norm(r["subject"]), norm(r["object"]), r["id"]) for r in todo])

    async def _embed_query(self, query):
        ae = getattr(self.embed, "aembed", None)
        return await ae(query) if ae is not None else await aio.run_blocking(self.embed, query)

    def _degraded(self) -> bool:
        meta_fn = getattr(self.embed, "meta", None)
        return bool(meta_fn().get("degraded", False)) if callable(meta_fn) else False

    async def arecall(self, query, k=5, kinds=None, min_sim=MIN_SIM, hops=0, reinforce=True, _ids=False):
        """H-C1: the query is embedded on the loop by the async embedder; row work runs off the loop."""
        q = await self._embed_query(query)
        return await aio.run_blocking(lambda: self.recall(query, k, kinds, min_sim, hops, _ids=_ids, _q=q, reinforce=reinforce))

    async def acontext(self, query, k=5, for_claude=False, hops=1) -> str:
        if for_claude and not await aio.run_blocking(self.memory.share_with_claude):
            return ""
        if not memory_gate.wants_memory(query):
            return ""
        got = await self.arecall(query, k=10, hops=hops, reinforce=False, min_sim=0.0, _ids=True)
        keep = memory_gate.select(got, degraded=self._degraded())
        touch_ids = [m["id"] for m in keep if m.get("source") == "memory" and "id" in m]
        if touch_ids:
            await aio.run_blocking(self.memory.touch, touch_ids)
        return ("What you know about the user (use only when relevant, never recite it):\n" + "\n".join(f"- {g['text']}" for g in keep)) if keep else ""

    def context(self, query, k=5, for_claude=False, hops=1) -> str:
        if for_claude and not self.memory.share_with_claude():
            return ""
        if not memory_gate.wants_memory(query):
            return ""
        got = self.recall(query, k=10, hops=hops, reinforce=False, min_sim=0.0, _ids=True)
        keep = memory_gate.select(got, degraded=self._degraded())
        touch_ids = [m["id"] for m in keep if m.get("source") == "memory" and "id" in m]
        if touch_ids:
            self.memory.touch(touch_ids)
        return ("What you know about the user (use only when relevant, never recite it):\n" + "\n".join(f"- {g['text']}" for g in keep)) if keep else ""

    def history(self, subject, predicate) -> list[dict]:
        """How a belief changed, oldest first - the superseded values `recall` deliberately leaves out (DB-G4)."""
        return self.cortex.history_of(subject, predicate)

    @dbcall
    def entity_graph(self, limit=60) -> dict:
        """Entities (with alias and episode counts) and the active semantic triples between things - for the dashboard."""
        if self.entities is None:
            return {"entities": [], "edges": []}
        c = self.entities.st.conn
        ents = [dict(r) for r in c.execute(
            "select e.id, e.name, e.type, (select count(*) from cortex_entity_alias a where a.entity_id=e.id) aliases, "
            "(select count(*) from episode_entity t where t.entity_id=e.id) episodes from cortex_entity e order by episodes desc, e.id desc limit ?",
            (limit,))] if c.execute("select 1 from sqlite_master where name='episode_entity'").fetchone() else [
            dict(r) | {"episodes": 0} for r in c.execute(
                "select e.id, e.name, e.type, (select count(*) from cortex_entity_alias a where a.entity_id=e.id) aliases from cortex_entity e limit ?", (limit,))]
        edges = [dict(r) for r in self.cortex.st.conn.execute(
            "select subject, predicate, object from cortex_memory where kind='semantic' and deprecated_at is null and context not like 'mem:%' "
            "and predicate<>'alias_of' order by id desc limit ?", (limit,))]
        return {"entities": ents, "edges": edges}

    # ------------------------------------------------------------------ hygiene (DB-M6)
    @dbcall
    def export(self) -> dict:
        c = self.cortex.st.conn
        return {"memories": self.memory.list(include_deleted=False, limit=100000),
                "cortex": [dict(r) for r in c.execute("select * from cortex_memory order by id")]}

    def forget_preview(self, query, k=10) -> list[dict]:
        """What `forget(query)` would remove: the best matches, nothing changed yet."""
        return self.recall(query, k=k, min_sim=0.2, _ids=True)

    @dbcall
    def forget(self, items, audit=None, query="") -> int:
        """Delete exactly the previewed rows: memory rows are soft-deleted, cortex rows deprecated. Audited."""
        n = 0
        for it in items:
            if it["source"] == "memory":
                self.memory.delete(it["id"])
                n += 1
            elif it["source"] == "cortex":
                with self.cortex.st.conn:
                    self.cortex.st.conn.execute("update cortex_memory set deprecated_at=? where id=? and deprecated_at is null",
                                                (datetime.datetime.now(datetime.UTC).isoformat(), it["id"]))
                n += 1
        if audit is not None:
            audit.record("user", "memory.forget", query[:80], meta={"deleted": n})
        return n

    @dbcall
    def health(self, stale_days=180) -> dict:
        now = datetime.datetime.now(datetime.UTC)
        mem = self.memory.list()
        stale = sum(1 for m in mem if not m["pinned"] and _age_days(m["last_used"] or m["updated_at"], now) > stale_days)
        c = self.cortex.st.conn
        one = lambda sql: c.execute(sql).fetchone()[0]  # noqa: E731
        active = one("select count(*) from cortex_memory where deprecated_at is null")
        superseded = one("select count(*) from cortex_memory where superseded_by is not null")
        chars = sum(len(m["text"]) for m in mem)
        deg = getattr(self.embed, "meta", None)
        return {"memories": len(mem), "pinned": sum(1 for m in mem if m["pinned"]), "stale": stale, "cortex_active": active,
                "superseded": superseded, "token_estimate": chars // 4,
                "degraded": bool(deg()["degraded"]) if deg else False}

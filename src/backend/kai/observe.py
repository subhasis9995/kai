"""observe() (DB-P1): the one door through which what happens to the user - a mail, a chat line, a browser result, a file, a
transcript - becomes memory. Order: sensitive filter -> episodic write -> entity extraction + tags -> optional goal
alignment -> (files and mail) document index. Idempotent by (source, ref). Secrets are never stored: a sensitive text is
recorded as seen-and-skipped so it is not retried, but its content is dropped."""
import datetime
import hashlib
import logging

from . import aio
from .docrag import DocIndex
from .entities import EntityStore, extract_entities
from .memory import _SENSITIVE
from .memory_cortex import MemoryCortex
from .store import dbcall

log = logging.getLogger("kai.observe")
SCHEMA = """
create table if not exists observed(
  source text not null, ref text not null, ts text not null, status text not null, episode_id integer, goal_id integer,
  primary key(source, ref));
create table if not exists episode_entity(
  episode_id integer not null, entity_id integer not null, primary key(episode_id, entity_id));
create index if not exists episode_entity_e on episode_entity(entity_id);
"""
INDEXED_KINDS = {"file", "mail", "transcript"}


class Observer:
    def __init__(self, store, cortex: MemoryCortex, entities: EntityStore, ask=None, align=None, docs: DocIndex | None = None):
        """`ask(kind, prompt) -> str` is the L-tier entity extractor (None = regex only); `align(text) -> goal id | None`."""
        self.st, self.cortex, self.entities, self.ask, self.align, self.docs = store, cortex, entities, ask, align, docs
        store.conn.executescript(SCHEMA)

    @dbcall
    def _seen(self, source, ref) -> bool:
        return self.st.conn.execute("select 1 from observed where source=? and ref=?", (source, ref)).fetchone() is not None

    @dbcall
    def _mark(self, source, ref, status, episode_id=None, goal_id=None):
        with self.st.conn:
            self.st.conn.execute("insert or ignore into observed(source,ref,ts,status,episode_id,goal_id) values(?,?,?,?,?,?)",
                                 (source, ref, datetime.datetime.now(datetime.UTC).isoformat(), status, episode_id, goal_id))

    @dbcall
    def _tag(self, episode_id, entity_ids):
        with self.st.conn:
            self.st.conn.executemany("insert or ignore into episode_entity(episode_id,entity_id) values(?,?)", [(episode_id, e) for e in entity_ids])

    @dbcall
    def entities_of(self, episode_id) -> list[dict]:
        return [dict(r) for r in self.st.conn.execute(
            "select e.id, e.name, e.type from episode_entity t join cortex_entity e on e.id=t.entity_id where t.episode_id=? order by e.name", (episode_id,))]

    @dbcall
    def episodes_for(self, entity_id) -> list[dict]:
        return [dict(r) for r in self.st.conn.execute(
            "select c.* from episode_entity t join cortex_memory c on c.id=t.episode_id where t.entity_id=? order by c.id desc", (entity_id,))]

    async def observe(self, source: str, kind: str, text: str, meta: dict | None = None) -> dict:
        meta = meta or {}
        text = (text or "").strip()
        ref = str(meta.get("ref") or "").strip()
        if not text or not ref:
            return {"status": "skipped", "reason": "empty" if not text else "no ref"}
        if await aio.run_blocking(self._seen, source, ref):
            return {"status": "duplicate"}
        if _SENSITIVE.search(text):   # drop the content, remember only that we saw it
            await aio.run_blocking(self._mark, source, ref, "sensitive")
            return {"status": "skipped", "reason": "sensitive"}
        ents = await extract_entities(text, self.ask)
        ids = await aio.run_blocking(lambda: [self.entities.upsert(e["name"], e["type"], e.get("aliases", ())) for e in ents])
        title = str(meta.get("title") or text[:80]).strip()
        summary = f"[{kind}] {title}"[:200]
        details = text[:500] + (f"\nEntities: {', '.join(e['name'] for e in ents)}" if ents else "")
        eid = await aio.run_blocking(self.cortex.remember_episodic, f"{source}:{ref}", summary, details)
        await aio.run_blocking(self._tag, eid, ids)
        goal_id = None
        if self.align is not None:
            try:
                goal_id = await aio.run_blocking(self.align, text)
            except Exception:  # noqa: BLE001 - alignment is a bonus
                goal_id = None
        if self.docs is not None and kind in INDEXED_KINDS:
            await aio.run_blocking(self.docs.index_text, f"{source}:{ref}", text)
        await aio.run_blocking(self._mark, source, ref, "observed", eid, goal_id)
        return {"status": "observed", "episode_id": eid, "entities": ents, "goal_id": goal_id}

    # ------------------------------------------------------------------ source adapters (PD-51)
    @staticmethod
    def _ref(*parts) -> str:
        return hashlib.sha1("|".join(str(p) for p in parts).encode()).hexdigest()[:16]

    async def observe_chat(self, sid, text):
        return await self.observe("chat", "chat", text, {"ref": f"{sid}:{self._ref(text)}", "title": text[:60]})

    async def observe_mail(self, mail_id, sender, subject, snippet=""):
        return await self.observe("mail", "mail", f"{sender}: {subject}\n{snippet}".strip(), {"ref": str(mail_id), "title": subject})

    async def observe_browser(self, run_id, goal, final):
        return await self.observe("browser", "browser", f"{goal}\n{final}", {"ref": str(run_id), "title": goal})

    async def observe_file(self, name, sha, text):
        return await self.observe("file", "file", text, {"ref": f"{name}:{sha[:12]}", "title": name})

    def observe_file_sync(self, name, sha, text):
        """For callers on a worker thread (the attachment store)."""
        try:
            return aio.run_sync(self.observe_file(name, sha, text), timeout=60)
        except Exception:  # noqa: BLE001 - memory is a bonus; an upload must not fail because of it
            log.warning("observe file failed", exc_info=True)
            return None

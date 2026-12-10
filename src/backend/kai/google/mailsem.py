"""'About X' search over stored mail (PMS-12 / MS-09 stage 2): embeddings of subject + snippet + sender, ranked by cosine.

Vectors live in `mail_vec` (one per message, tagged with the embedder so a model change re-embeds). Bodies are never stored or embedded.
Embedding is lazy: only mail that a semantic query could touch is embedded, in small batches, off the event loop."""
import json
import math

from .. import aio
from ..store import dbcall

SCHEMA = """create table if not exists mail_vec(account_id text not null, msg_id text not null, tag text not null, vec text not null,
  primary key(account_id, msg_id));"""


def _text(m: dict) -> str:
    return " | ".join(x for x in (m.get("subject"), m.get("from_name") or m.get("from_addr"), m.get("snippet")) if x)[:600]


def _cos(a: list[float], b: list[float]) -> float:
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(x * x for x in b))
    return sum(x * y for x, y in zip(a, b, strict=False)) / (na * nb) if na and nb else 0.0


class MailSemantic:
    def __init__(self, store, embed):
        """`embed` is the memory embedder: `await embed.aembed(text) -> (tag, vec)` when present, else `embed(text)`."""
        self.store, self.embed = store, embed
        store.st.conn.executescript(SCHEMA)

    async def _vec(self, text: str) -> tuple[str, list[float]]:
        a = getattr(self.embed, "aembed", None)
        return await a(text) if a else await aio.run_blocking(self.embed, text)

    @dbcall
    def _have(self, rows: list[dict]) -> dict[tuple[str, str], tuple[str, list[float]]]:
        out = {}
        for m in rows:
            r = self.store.st.conn.execute("select tag, vec from mail_vec where account_id=? and msg_id=?", (m["account_id"], m["msg_id"])).fetchone()
            if r:
                out[(m["account_id"], m["msg_id"])] = (r["tag"], json.loads(r["vec"]))
        return out

    @dbcall
    def _put(self, account_id: str, msg_id: str, tag: str, vec: list[float]) -> None:
        with self.store.st.conn:
            self.store.st.conn.execute("insert or replace into mail_vec(account_id,msg_id,tag,vec) values(?,?,?,?)",
                                       (account_id, msg_id, tag, json.dumps(vec)))

    async def rank(self, query: str, rows: list[dict], limit: int = 10) -> list[dict]:
        """The `rows` (stored messages, e.g. everything a filter matched) ordered by closeness to `query`; embeds what is missing."""
        if not rows or not query.strip():
            return rows[:limit]
        tag, q = await self._vec(query)
        have = await aio.run_blocking(self._have, rows)
        scored = []
        for m in rows:
            key = (m["account_id"], m["msg_id"])
            t, v = have.get(key, ("", []))
            if t != tag or not v:
                t, v = await self._vec(_text(m))
                if t == tag:
                    await aio.run_blocking(self._put, *key, t, v)
            scored.append((_cos(q, v) if t == tag else 0.0, m))
        scored.sort(key=lambda x: (-x[0], -x[1]["date_ts"]))
        return [m for _, m in scored[:limit]]

"""Persisted mail triage (PMS-04 / MS-06): rules run when a message is stored, the local LLM improves it later in batches of 12
and adds topic tags. A message is triaged once; only a changed subject or snippet triggers it again."""
import hashlib
import logging

from .. import aio
from .categorizer import classify_email, classify_emails_with_llm, is_obvious_auto

log = logging.getLogger("kai.google.mailtriage")
BATCH = 12
MAX_TRIES = 3


def content_hash(subject: str, snippet: str) -> str:
    return hashlib.sha1(f"{subject}\n{snippet}".encode(), usedforsecurity=False).hexdigest()[:12]


def as_message(row: dict) -> dict:
    """A stored row in the shape the classifier reads."""
    frm = f"{row['from_name']} <{row['from_addr']}>" if row.get("from_name") else row.get("from_addr", "")
    return {"id": row["msg_id"], "_account": row["account_id"], "from": frm, "to": row.get("to_addr", ""), "subject": row.get("subject", ""),
            "snippet": row.get("snippet", ""), "body": "", "auto_submitted": row.get("auto_submitted", ""),
            "list_unsubscribe": row.get("list_unsub", ""), "precedence": row.get("precedence", "")}


class MailTriage:
    def __init__(self, store, llm_fn=None):
        """`store` is a MailStore; `llm_fn()` returns the local-tier BrainLLM (or None when no model is available)."""
        self.store, self.llm_fn = store, llm_fn

    async def _db(self, fn, *a, **kw):
        return await aio.run_blocking(fn, *a, **kw)

    async def ensure_rules(self, account_id: str, msg_ids: list[str]) -> int:
        """Rules triage for messages that have none yet, or whose subject/snippet changed. Returns how many were (re)done."""
        done = 0
        for mid in msg_ids:
            row = await self._db(self.store.get, account_id, mid)
            if not row:
                continue
            h = content_hash(row["subject"], row["snippet"])
            have = await self._db(self.store.triage_get, account_id, mid)
            if have and have["content_hash"] == h:
                continue
            res = classify_email(as_message(row))
            await self._db(self.store.triage_put, account_id, mid, category=res["category"], urgency=res["urgency"],
                           reason=res["attention_reason"], summary=res["summary"], topics=[], source="rules", content_hash=h,
                           extra={"is_manager": bool(res.get("is_manager")), "action_needed": res.get("action_needed", "")})
            done += 1
        return done

    async def ensure_untriaged(self, limit: int = 500) -> int:
        """Rules triage for every stored message that has none (new mail, or a crash between storing and triaging)."""
        by_acct: dict[str, list[str]] = {}
        for acct, mid in await self._db(self.store.untriaged, limit):
            by_acct.setdefault(acct, []).append(mid)
        return sum([await self.ensure_rules(a, ids) for a, ids in by_acct.items()])

    async def drain(self, max_batches: int = 50) -> int:
        """Send rules-only mail to the local LLM, 12 at a time, until none is left. Returns how many got an LLM result."""
        improved = 0
        for _ in range(max_batches):
            llm = self.llm_fn() if self.llm_fn else None
            if llm is None:
                break
            rows = await self._db(self.store.triage_pending, BATCH)
            if not rows:
                break
            msgs = [as_message(r) for r in rows]
            skip = [(r, m) for r, m in zip(rows, msgs, strict=True) if is_obvious_auto(m, classify_email(m))]
            for r, _m in skip:
                await self._db(self.store.triage_bump, r["account_id"], [r["msg_id"]], MAX_TRIES)
            asked = [(r, m) for r, m in zip(rows, msgs, strict=True) if (r, m) not in skip]
            if not asked:
                continue
            res = await classify_emails_with_llm([m for _, m in asked], llm=llm, cache=None)
            for (r, _m), out in zip(asked, res, strict=True):
                if "topics" in out:       # only an LLM answer carries topics
                    await self._db(self.store.triage_put, r["account_id"], r["msg_id"], category=out["category"], urgency=out["urgency"],
                                   reason=out["attention_reason"], summary=out["summary"], topics=out["topics"], source="llm",
                                   content_hash=r["content_hash"], llm_tried=MAX_TRIES,
                                   extra={"is_manager": bool(out.get("is_manager")), "action_needed": out.get("action_needed", "")})
                    improved += 1
                else:
                    await self._db(self.store.triage_bump, r["account_id"], [r["msg_id"]])
        return improved

"""Stored action reviews (A-T4). Extends the idea of approvals.py for tool calls.

A review binds exact args (canonical hash), account, version and expiry. Approve executes only if all still match.
Decisions are compare-and-swap so concurrent approve/reject cannot both win. Existing `approval` table is untouched."""
from __future__ import annotations

import datetime
import hashlib
import json
import uuid

from .errors import Conflict, NotFound, ReviewExpired
from .store import dbcall, ensure_column

SCHEMA = """
create table if not exists review(
  id text primary key, created text not null, expires text not null, status text not null,
  tool text not null, risk text not null, task_id integer, account text not null default '',
  args_json text not null, args_hash text not null, version integer not null default 1,
  summary text not null default '', provenance text not null default '{}', reason text not null default '',
  decided_at text, result text);
create index if not exists review_status on review(status);
"""
PENDING, APPROVED, REJECTED, EXPIRED, SUPERSEDED, EXECUTED, UNCERTAIN, FAILED = (
    "pending", "approved", "rejected", "expired", "superseded", "executed", "uncertain", "failed")


def canonical(args: dict) -> str:
    return json.dumps(args, sort_keys=True, separators=(",", ":"), default=str)


def args_hash(args: dict) -> str:
    return hashlib.sha256(canonical(args).encode()).hexdigest()


def _now():
    return datetime.datetime.now(datetime.UTC)


class Reviews:
    def __init__(self, store, audit=None, ttl_hours=24):
        self.st, self.audit, self.ttl = store, audit, ttl_hours
        store.conn.executescript(SCHEMA)
        ensure_column(store.conn, "review", "domain", "text not null default ''")  # PB-05: grant target for approve-and-allow
        ensure_column(store.conn, "review", "target", "text not null default '{}'")  # PB-12: what the args pointed at when proposed

    # ---- create / read
    @dbcall
    def create(self, tool, risk, args, *, task_id=None, account="", summary="", provenance=None, reason="", domain="", target=None) -> dict:
        rid = uuid.uuid4().hex[:16]
        now = _now()
        with self.st.conn:
            self.st.conn.execute(
                "insert into review(id,created,expires,status,tool,risk,task_id,account,args_json,args_hash,version,"
                "summary,provenance,reason,domain,target) values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (rid, now.isoformat(), (now + datetime.timedelta(hours=self.ttl)).isoformat(), PENDING, tool,
                 str(risk), task_id, account, canonical(args), args_hash(args), 1, summary[:300],
                 json.dumps(provenance or {}), reason[:200], (domain or "")[:255], json.dumps(target or {})))
        self._audit("review.create", rid, meta={"tool": tool, "risk": str(risk)})
        return self.get(rid)

    @dbcall
    def get(self, rid) -> dict:
        r = self.st.conn.execute("select * from review where id=?", (rid,)).fetchone()
        if r is None:
            raise NotFound(f"review {rid} not found")
        d = dict(r)
        d["args"] = json.loads(d.pop("args_json"))
        d["provenance"] = json.loads(d["provenance"])
        d["target"] = json.loads(d.get("target") or "{}")
        return d

    @dbcall
    def pending(self) -> list[dict]:
        self.expire_due()
        return [self.get(r["id"]) for r in self.st.conn.execute(
            "select id from review where status=? order by created", (PENDING,))]

    @dbcall
    def list(self, limit=100) -> list[dict]:
        return [self.get(r["id"]) for r in self.st.conn.execute(
            "select id from review order by created desc limit ?", (limit,))]

    # ---- transitions (compare-and-swap)
    def _cas(self, rid, frm, to, extra="", params=()):
        with self.st.conn:
            n = self.st.conn.execute(
                f"update review set status=?, decided_at=?{extra} where id=? and status=?",
                (to, _now().isoformat(), *params, rid, frm)).rowcount
        return n == 1

    @dbcall
    def expire_due(self) -> int:
        with self.st.conn:
            return self.st.conn.execute(
                "update review set status=? where status=? and expires<?", (EXPIRED, PENDING, _now().isoformat())).rowcount

    @dbcall
    def edit(self, rid, new_args: dict) -> dict:
        """Change args while pending: bumps version so an approval of the old version is refused."""
        with self.st.conn:
            n = self.st.conn.execute(
                "update review set args_json=?, args_hash=?, version=version+1 where id=? and status=?",
                (canonical(new_args), args_hash(new_args), rid, PENDING)).rowcount
        if n != 1:
            raise Conflict("review is not pending")
        return self.get(rid)

    @dbcall
    def approve(self, rid, *, version=None, current_account=None) -> dict:
        """Return the review ready to execute. Raises ReviewExpired/Conflict; never executes anything itself."""
        r = self.get(rid)
        if r["status"] == PENDING and r["expires"] < _now().isoformat():
            self._cas(rid, PENDING, EXPIRED)
            raise ReviewExpired("review expired", "Ask the agent to prepare the action again")
        if r["status"] != PENDING:
            raise Conflict(f"review is {r['status']}")
        if version is not None and version != r["version"]:
            raise Conflict("review changed since you looked", "Open it again and re-check the exact action")
        if current_account is not None and current_account != r["account"]:
            self._cas(rid, PENDING, SUPERSEDED)
            raise Conflict("account changed", "Review superseded; the action must be prepared again")
        if args_hash(r["args"]) != r["args_hash"]:
            self._cas(rid, PENDING, REJECTED)
            raise Conflict("review arguments were altered", "Rejected for safety")
        if not self._cas(rid, PENDING, APPROVED):
            raise Conflict("review already decided")
        self._audit("review.approve", rid, meta={"tool": r["tool"]})
        return self.get(rid)

    @dbcall
    def reject(self, rid) -> dict:
        if not self._cas(rid, PENDING, REJECTED):
            raise Conflict("review is not pending")
        self._audit("review.reject", rid)
        return self.get(rid)

    def finish(self, rid, status, result=""):
        """approved -> executed | uncertain | failed."""
        if status not in (EXECUTED, UNCERTAIN, FAILED):
            raise ValueError(status)
        if not self._cas(rid, APPROVED, status, ", result=?", (str(result)[:500],)):
            raise Conflict("review is not approved")

    @dbcall
    def invalidate_account(self, account: str) -> int:
        """Disconnect / account switch: pending work bound to it can never run."""
        with self.st.conn:
            n = self.st.conn.execute("update review set status=? where status=? and account=?",
                                     (SUPERSEDED, PENDING, account)).rowcount
        if n:
            self._audit("review.invalidate", account, meta={"count": n})
        return n

    def _audit(self, action, target, meta=None):
        if self.audit:
            self.audit.record("user", action, target, meta=meta)

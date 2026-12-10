"""Site/tool grants (A-T8): what the user has allowed the agent to do on which domain.
kinds: read | interact | login. A grant on `example.com` also covers `www.example.com`."""
from __future__ import annotations

import datetime

from .errors import Validation
from .store import dbcall

KINDS = ("read", "interact", "login", "script", "cookies")  # script/cookies: browser evaluate_js and cookie tools (X-B4)
SCHEMA = """
create table if not exists grant_(
  domain text not null, kind text not null, ts text not null, source text not null default 'user',
  primary key(domain, kind));
"""


def norm(domain: str) -> str:
    return (domain or "").strip().lower().lstrip(".")


class Grants:
    def __init__(self, store, audit=None):
        self.st, self.audit = store, audit
        store.conn.executescript(SCHEMA)

    @dbcall
    def allow(self, domain: str, kind: str, source="user"):
        d = norm(domain)
        if not d or kind not in KINDS:
            raise Validation("bad grant", f"kind must be one of {KINDS}")
        with self.st.conn:
            self.st.conn.execute(
                "insert or replace into grant_(domain,kind,ts,source) values(?,?,?,?)",
                (d, kind, datetime.datetime.now(datetime.UTC).isoformat(), source))
        if self.audit:
            self.audit.record("user", "grant.allow", d, meta={"kind": kind})

    @dbcall
    def revoke(self, domain: str, kind: str | None = None) -> int:
        d = norm(domain)
        with self.st.conn:
            n = self.st.conn.execute(
                "delete from grant_ where domain=?" + (" and kind=?" if kind else ""),
                (d, kind) if kind else (d,)).rowcount
        if self.audit and n:
            self.audit.record("user", "grant.revoke", d, meta={"kind": kind or "all"})
        return n

    @dbcall
    def list(self) -> list[dict]:
        return [dict(r) for r in self.st.conn.execute("select * from grant_ order by domain, kind")]

    @dbcall
    def covers(self, domain: str, kind: str) -> bool:
        d = norm(domain)
        while d:
            if self.st.conn.execute("select 1 from grant_ where domain=? and kind=?", (d, kind)).fetchone():
                return True
            d = d.split(".", 1)[1] if "." in d else ""
        return False

    @dbcall
    def for_domain(self, domain: str) -> set:
        """Grant set in the shape policy.Ctx expects: {(domain, kind)} for every covered kind."""
        d = norm(domain)
        return {(d, k) for k in KINDS if self.covers(d, k)} if d else set()

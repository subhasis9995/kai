"""Persisted per-app desktop control grants (C-D4).

A small parallel table to `grants.Grants` rather than a reuse of it: `Grants.covers()` walks dot-suffix
domain parents (`example.com` covers `www.example.com`) via `norm()`'s URL-shaped normalization - that
relationship does not exist for a bare executable name like `notepad.exe`, so repurposing `grant_` would
mean either abusing its `domain` column for something it was not shaped for, or teaching it a second,
unrelated normalization rule. A ~40-line parallel table keeps both call sites honest about what they mean.

Unlike browser grants (`read`/`interact`/`login`), a desktop app grant is a single yes/no: once an app is
allowed, every desktop_* tool may act on its windows (scoped further per-call by risk classification -
`classify_desktop_click` - and the kill switch, same as before). There is no "read-only" tier for desktop
because even perception (a UI tree walk) is scoped to a named app, not a public resource."""
from __future__ import annotations

import datetime

from ..errors import Validation
from ..store import dbcall

SCHEMA = """
create table if not exists desktop_grant_(
  app text not null primary key, ts text not null, source text not null default 'user');
"""


def norm_app(name: str) -> str:
    return (name or "").strip().lower().removesuffix(".exe")


class DesktopGrants:
    def __init__(self, store, audit=None):
        self.st, self.audit = store, audit
        store.conn.executescript(SCHEMA)

    @dbcall
    def allow(self, app: str, source: str = "user"):
        a = norm_app(app)
        if not a:
            raise Validation("bad app name", "Give a real executable or app name")
        with self.st.conn:
            self.st.conn.execute(
                "insert or replace into desktop_grant_(app,ts,source) values(?,?,?)",
                (a, datetime.datetime.now(datetime.UTC).isoformat(), source))
        if self.audit:
            self.audit.record("user", "desktop_grant.allow", a)

    @dbcall
    def revoke(self, app: str) -> int:
        a = norm_app(app)
        with self.st.conn:
            n = self.st.conn.execute("delete from desktop_grant_ where app=?", (a,)).rowcount
        if self.audit and n:
            self.audit.record("user", "desktop_grant.revoke", a)
        return n

    @dbcall
    def list(self) -> list[dict]:
        return [dict(r) for r in self.st.conn.execute("select * from desktop_grant_ order by app")]

    @dbcall
    def is_granted(self, app: str) -> bool:
        a = norm_app(app)
        if not a:
            return False
        return self.st.conn.execute("select 1 from desktop_grant_ where app=?", (a,)).fetchone() is not None

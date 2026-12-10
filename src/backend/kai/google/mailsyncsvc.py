"""Runs the Gmail / IMAP sync engines for the connected mailboxes and triages what they store (PMS-06 / MS-07).

One lock per account (a second request while one runs is a no-op), one background triage drain at a time, and nothing here
ever raises for the other mailboxes when one fails."""
import asyncio
import datetime
import logging
import time

from .. import aio
from .mailsync import GmailSync, ImapSync

log = logging.getLogger("kai.google.mailsyncsvc")


class MailSyncService:
    def __init__(self, router, store, triage, *, settings=None, clock=time.time):
        """`router` is the MailRouter, `store` a MailStore, `triage` a MailTriage; `settings(key, default)` reads app settings."""
        self.router, self.store, self.triage, self.clock = router, store, triage, clock
        self._settings = settings
        self._settings_store = None          # the app Store, set by build_google, for the legacy import
        self.semantic = None                 # MailSemantic, set by build_google, for about: queries
        self._locks: dict[str, asyncio.Lock] = {}
        self._drain: asyncio.Task | None = None
        self._cancel: set[str] = set()
        self._jobs: dict[str, dict] = {}      # first syncs and backfills in progress, for the work board

    # ---- what can be synced
    def window_days(self) -> int:
        try:
            return max(1, int((self._settings("mail.sync_window_days", 7) if self._settings else 7) or 7))
        except (TypeError, ValueError):
            return 7

    @staticmethod
    def kind(account_id: str) -> str:
        return "gmail" if str(account_id).startswith("google:") else "imap" if str(account_id).startswith("imap:") else ""

    def provider(self, account_id: str):
        resolve = getattr(self.router, "resolve_provider", None)
        return resolve(account_id) if resolve else None

    def capable(self, account_id: str) -> bool:
        """True when this mailbox's provider has the sync calls (the real Gmail and IMAP providers do; test doubles may not)."""
        try:
            p = self.provider(account_id)
        except Exception:  # noqa: BLE001 - an unresolvable account is simply not syncable
            return False
        return (self.kind(account_id) == "gmail" and hasattr(p, "history")) or (self.kind(account_id) == "imap" and hasattr(p, "list_uids"))

    # ---- sync
    async def sync(self, account_id: str, *, cancel=None, progress=None) -> dict:
        """Sync one mailbox now. Returns {mode, new: [ids], cancelled?}; mode 'busy' when a sync of it is already running."""
        lock = self._locks.setdefault(account_id, asyncio.Lock())
        if lock.locked():
            return {"mode": "busy", "new": []}
        async with lock:
            engine = GmailSync if self.kind(account_id) == "gmail" else ImapSync
            if (self.store.sync_get(account_id) or {}).get("phase") != "ready":      # only a first sync / resume is a visible job
                self._jobs[account_id] = {"started": datetime.datetime.now(datetime.UTC).isoformat(), "stored": 0}

            def _progress(n):
                if account_id in self._jobs:
                    self._jobs[account_id]["stored"] = n
                if progress:
                    progress(n)

            try:
                out = await engine(self.store, self.provider(account_id), account_id, clock=self.clock, window_days=self.window_days(),
                                   cancel=lambda: account_id in self._cancel or bool(cancel and cancel()), progress=_progress).run()
                await self.triage.ensure_untriaged()
                if out["mode"] in ("initial", "resync") and not out.get("cancelled"):
                    await self.import_legacy(account_id)
                    await aio.run_blocking(self.store.mark_all_notified, account_id)      # existing mail is not "new mail arrived"
            finally:
                self._jobs.pop(account_id, None)
                self._cancel.discard(account_id)
        self.kick_triage()
        return out

    def retention_days(self) -> int:
        try:
            return max(1, int((self._settings("mail.retention_days", 90) if self._settings else 90) or 90))
        except (TypeError, ValueError):
            return 90

    async def backfill(self, account_id: str, *, until_ts: int | None = None, count: int = 50, max_pages: int = 20) -> dict:
        """Load older mail on request: back to `until_ts` (never past the retention window), `count` per page.
        Returns {added, floor_ts, complete, pages, limit?}; 'busy' while another sync of this mailbox runs."""
        lock = self._locks.setdefault(account_id, asyncio.Lock())
        if lock.locked():
            return {"added": 0, "busy": True, "complete": False, "pages": 0, "floor_ts": 0}
        limit_ts = int(self.clock()) - self.retention_days() * 86400
        want = max(int(until_ts or 0), limit_ts)
        async with lock:
            engine = (GmailSync if self.kind(account_id) == "gmail" else ImapSync)(
                self.store, self.provider(account_id), account_id, clock=self.clock, window_days=self.window_days(),
                cancel=lambda: account_id in self._cancel)
            job = {"started": datetime.datetime.now(datetime.UTC).isoformat(), "stored": 0, "visible": False}
            self._jobs[account_id] = job

            def page(n):
                job["stored"] = n
                job["visible"] = n > 200               # a short backfill is silent; a long one shows on the work board

            try:
                out = await engine.backfill(count=count, until_ts=want, max_pages=max_pages, on_page=page)
                await self.triage.ensure_untriaged()
                await aio.run_blocking(self.store.mark_all_notified, account_id)         # old mail is not "new mail arrived"
            finally:
                self._jobs.pop(account_id, None)
                self._cancel.discard(account_id)
        if out["floor_ts"] and 1 < out["floor_ts"] <= limit_ts:
            out["limit"] = "retention"                   # older than what Kai keeps; raise mail.retention_days to go further
        self.kick_triage()
        return out

    async def purge(self) -> int:
        """Retention (MS-11): drop stored mail older than `mail.retention_days` and raise each mailbox's floor to match."""
        cutoff = int(self.clock()) - self.retention_days() * 86400
        gone = await aio.run_blocking(self.store.purge_before, cutoff)
        for a in self.router.list_accounts():
            s = self.store.sync_get(a["id"]) or {}
            if s and int(s.get("backfill_floor_ts") or 0) < cutoff:
                await aio.run_blocking(self.store.sync_set, a["id"], backfill_floor_ts=cutoff)
        return gone

    async def import_legacy(self, account_id: str) -> int:
        """One-time (per mailbox) import of the old per-message settings (MS-12): `mail.dismissed` -> dismissed rows,
        `automation.mail_seen` -> notified. Needs the mailbox's mail to be stored already, so it runs after a first sync."""
        if not self._settings_store:
            return 0
        st = self._settings_store
        done = list(st.get_setting("mail.sync_import_v1", []) or [])
        if account_id in done:
            return 0
        n = 0
        for key, field, value in (("mail.dismissed", "dismissed", 1), ("automation.mail_seen", "notified_ts", int(self.clock()))):
            for k in st.get_setting(key, []) or []:
                k = str(k)
                if not k.startswith(f"{account_id}:"):
                    continue
                msg_id = k[len(account_id) + 1:]
                if await aio.run_blocking(self.store.get, account_id, msg_id):
                    await aio.run_blocking(self.store.set_fields, account_id, msg_id, **{field: value})
                    n += 1
        st.set_setting("mail.sync_import_v1", [*done, account_id])
        return n

    def cancel(self, account_id: str) -> None:
        """Ask a running first sync to stop after its current page (it resumes from there next time)."""
        self._cancel.add(account_id)

    def cancel_requested(self, account_id: str) -> bool:
        return account_id in self._cancel

    def jobs(self) -> list[dict]:
        out = []
        labels = {a["id"]: a.get("label") or a.get("email") or a["id"] for a in self.router.list_accounts()}
        for aid, j in self._jobs.items():
            if j.get("visible", True):
                out.append({"id": aid, "label": labels.get(aid, aid), **j})
        return out

    async def sync_all(self, only: str = "") -> dict[str, dict]:
        """Every syncable mailbox (or just `only`). A failing mailbox reports {'error': ...} and never stops the others."""
        out: dict[str, dict] = {}
        for a in self.router.list_accounts():
            aid = a["id"]
            if (only and aid != only) or not self.capable(aid):
                continue
            try:
                r = await self.sync(aid)
                out[aid] = {"mode": r["mode"], "new": len(r["new"]), **({"cancelled": True} if r.get("cancelled") else {})}
            except Exception as e:  # noqa: BLE001
                log.warning("mail sync failed for %s: %s", aid, e)
                out[aid] = {"error": str(e)[:200]}
        return out

    # ---- triage in the background
    def kick_triage(self) -> None:
        if self._drain is None or self._drain.done():
            self._drain = asyncio.get_running_loop().create_task(self._run_drain())

    async def _run_drain(self) -> None:
        try:
            await self.triage.drain()
        except Exception:  # noqa: BLE001 - LLM triage is an enhancement
            log.warning("mail triage drain failed", exc_info=True)

    async def wait_idle(self) -> None:
        if self._drain is not None:
            await asyncio.shield(self._drain)

    # ---- state for the UI
    def states(self) -> dict:
        rows = []
        for a in self.router.list_accounts():
            aid = a["id"]
            s = self.store.sync_get(aid) or {}
            rows.append({"account": aid, "label": a.get("label") or a.get("email") or aid, "syncable": self.capable(aid),
                         "phase": s.get("phase", "never"), "last_sync_ts": s.get("last_sync_ts", ""), "floor_ts": s.get("backfill_floor_ts", 0),
                         "error": s.get("last_error", ""), "stored": self.store.message_count(aid),
                         "complete": 0 < int(s.get("backfill_floor_ts") or 0) <= 1})
        return {"accounts": rows, "queued_triage": self.store.pending_triage_count()}

"""Gmail incremental sync into the local mail store (PMS-02 / MS-03, MS-04).

First run: take the history cursor, list the last N days newest-first page by page, store each page, then mark the account ready.
Later runs: ask Gmail only for what changed since the cursor. A cursor Google no longer keeps (404) triggers one windowed resync.
The cursor only moves forward after the rows it covers are written, and a page token is saved after every page, so a crash or
a cancel resumes where it stopped.
"""
import datetime
import logging
import time

from .. import aio
from ..errors import NotFound

log = logging.getLogger("kai.google.mailsync")
DAY = 86400
SKIP_LABELS = {"SPAM", "TRASH", "DRAFT"}        # never stored; a message that gains one of them is dropped


def _iso() -> str:
    return datetime.datetime.now(datetime.UTC).isoformat()


class GmailSync:
    def __init__(self, store, gmail, account_id: str, *, clock=time.time, window_days: int = 7, page_size: int = 500,
                 cancel=None, progress=None):
        """`gmail` needs profile / list_ids / get_meta / history (see GmailProvider). `cancel()` is polled between pages;
        `progress(stored_so_far)` is called after each page (the work board hooks in here)."""
        self.store, self.gmail, self.account_id = store, gmail, account_id
        self.clock, self.window_days, self.page_size = clock, window_days, page_size
        self.cancel, self.progress = cancel, progress

    async def _db(self, fn, *a, **kw):
        return await aio.run_blocking(fn, *a, **kw)

    async def run(self) -> dict:
        """Sync once. Returns {mode: initial|incremental|resync, new: [ids not stored before], cancelled?: True}."""
        st = await self._db(self.store.sync_get, self.account_id)
        try:
            if st and st["phase"] == "ready" and st["cursor"]:
                try:
                    return await self._incremental(st)
                except NotFound:
                    log.info("gmail history expired for %s; resyncing the window", self.account_id)
                    return await self._initial(None, resync=True)
            return await self._initial(st)
        except Exception as e:
            await self._db(self.store.sync_set, self.account_id, last_error=str(e)[:200])
            raise

    async def backfill(self, *, count: int = 50, until_ts: int = 0, max_pages: int = 20, on_page=None) -> dict:
        """Fetch older mail, `count` messages per page, newest first below the stored window, until `until_ts` is covered (or the
        mailbox runs out). Lowers `backfill_floor_ts`; a floor of 1 means everything is stored."""
        acct = self.account_id
        st = await self._db(self.store.sync_get, acct)
        if not st or st["phase"] != "ready":
            return {"added": 0, "floor_ts": int((st or {}).get("backfill_floor_ts") or 0), "complete": False, "pages": 0, "skipped": "not synced yet"}
        floor, added, pages = int(st["backfill_floor_ts"] or 0), 0, 0
        while pages < max_pages and floor > max(until_ts, 1):
            bound = f" after:{until_ts}" if until_ts > 1 else ""
            ids, _ = await self.gmail.list_ids(f"before:{floor}{bound} -in:spam -in:trash -in:drafts", "", count)
            pages += 1
            if not ids:
                floor = until_ts if until_ts > 1 else 1
                await self._db(self.store.sync_set, acct, backfill_floor_ts=floor)
                break
            rows = [r for r in await self.gmail.get_meta(ids) if not SKIP_LABELS & set(r.get("labels") or [])]
            added += len(await self._db(self.store.upsert_messages, acct, rows))
            dated = [r["date_ts"] for r in rows if r.get("date_ts")]
            end = until_ts if until_ts > 1 else 1
            floor = end if len(ids) < count else min([*dated, floor - 1]) if dated else floor - 1
            await self._db(self.store.sync_set, acct, backfill_floor_ts=floor)
            if on_page:
                on_page(added)
            if self.cancel and self.cancel():
                break
        return {"added": added, "floor_ts": floor, "complete": floor <= 1, "pages": pages}

    # ---- first run, resume, and resync
    async def _initial(self, st: dict | None, resync: bool = False) -> dict:
        acct = self.account_id
        floor = int(self.clock()) - self.window_days * DAY
        query = f"newer_than:{self.window_days}d -in:spam -in:trash -in:drafts"
        resumed = bool(st and st["phase"] == "backfilling" and st["cursor"] and not resync)
        if resumed:
            token = st["page_token"]
        else:
            token = ""
            hid = (await self.gmail.profile())["history_id"]      # BEFORE listing: mail arriving meanwhile is found by history
            await self._db(self.store.sync_set, acct, kind="gmail", phase="backfilling", cursor=hid, page_token="", last_error="")
        mode = "resync" if resync else "initial"
        seen: set[str] = set()
        new: list[str] = []
        stored = 0
        while True:
            ids, nxt = await self.gmail.list_ids(query, token, self.page_size)
            if ids:
                rows = await self.gmail.get_meta(ids)
                keep = [r for r in rows if not SKIP_LABELS & set(r.get("labels") or [])]
                new += await self._db(self.store.upsert_messages, acct, keep)
                seen.update(ids)
                stored += len(keep)
            token = nxt
            await self._db(self.store.sync_set, acct, page_token=token)
            if self.progress:
                self.progress(stored)
            if not token:
                break
            if self.cancel and self.cancel():
                return {"mode": mode, "new": new, "cancelled": True}
        if resync and not resumed:       # the window was listed completely in this run, so anything stored but not listed is gone
            stale = [i for i in await self._db(self.store.ids_since, acct, floor) if i not in seen]
            if stale:
                await self._db(self.store.delete_messages, acct, stale)
        await self._db(self.store.sync_set, acct, phase="ready", page_token="", backfill_floor_ts=floor, last_sync_ts=_iso(), last_error="")
        return {"mode": mode, "new": new}

    # ---- every later run
    async def _incremental(self, st: dict) -> dict:
        acct = self.account_id
        added: list[str] = []
        deleted: set[str] = set()
        changed: list[str] = []
        token, latest = "", st["cursor"]
        while True:
            h = await self.gmail.history(st["cursor"], token)
            added += h["added"]
            deleted.update(h["deleted"])
            changed += h["changed"]
            latest = h["history_id"] or latest
            token = h["next"]
            if not token:
                break
        known = [i for i in dict.fromkeys(changed) if i not in set(added) and await self._db(self.store.get, acct, i)]
        want = [i for i in dict.fromkeys([*added, *known]) if i not in deleted]
        new: list[str] = []
        drop = set(deleted)
        if want:
            keep = []
            for r in await self.gmail.get_meta(want):
                (drop.add(r["id"]) if SKIP_LABELS & set(r.get("labels") or []) else keep.append(r))
            new = await self._db(self.store.upsert_messages, acct, keep)
        if drop:
            await self._db(self.store.delete_messages, acct, list(drop))
        await self._db(self.store.sync_set, acct, cursor=latest, last_sync_ts=_iso(), last_error="")
        return {"mode": "incremental", "new": new}


class ImapSync:
    """The same job for an IMAP INBOX: window first (newest uid first, saved per chunk), then `UID > last_uid`, plus a flag refresh
    of the stored window so reads and removals done in another client show up. A changed UIDVALIDITY means every stored uid is
    meaningless, so that account starts over."""

    def __init__(self, store, imap, account_id: str, *, clock=time.time, window_days: int = 7, chunk: int = 100,
                 cancel=None, progress=None):
        self.store, self.imap, self.account_id = store, imap, account_id
        self.clock, self.window_days, self.chunk = clock, window_days, chunk
        self.cancel, self.progress = cancel, progress

    async def _db(self, fn, *a, **kw):
        return await aio.run_blocking(fn, *a, **kw)

    async def run(self) -> dict:
        st = await self._db(self.store.sync_get, self.account_id)
        try:
            if st and st["phase"] == "ready" and st["kind"] == "imap":
                return await self._incremental(st)
            return await self._initial(st)
        except Exception as e:
            await self._db(self.store.sync_set, self.account_id, last_error=str(e)[:200])
            raise

    async def _initial(self, st: dict | None, resync: bool = False) -> dict:
        acct = self.account_id
        floor = int(self.clock()) - self.window_days * DAY
        info = await self.imap.list_uids(since_ts=floor)
        uv = info["uidvalidity"]
        resumed = bool(st and st["phase"] == "backfilling" and st["kind"] == "imap" and st["uidvalidity"] == uv and not resync)
        uids = sorted(info["uids"], reverse=True)
        if resumed:
            if st["page_token"]:
                uids = [u for u in uids if u < int(st["page_token"])]
        else:
            if st and st["uidvalidity"] and st["uidvalidity"] != uv:
                resync = True
                await self._db(self.store.delete_account, acct)
            await self._db(self.store.sync_set, acct, kind="imap", uidvalidity=uv, last_uid=max(info["uidnext"] - 1, 0),
                           phase="backfilling", page_token="", cursor="", last_error="")
        new: list[str] = []
        stored = 0
        for i in range(0, len(uids), self.chunk):
            part = uids[i:i + self.chunk]
            rows = await self.imap.fetch_headers(part)
            new += await self._db(self.store.upsert_messages, acct, rows)
            stored += len(rows)
            await self._db(self.store.sync_set, acct, page_token=str(min(part)))
            if self.progress:
                self.progress(stored)
            if self.cancel and i + self.chunk < len(uids) and self.cancel():
                return {"mode": "resync" if resync else "initial", "new": new, "cancelled": True}
        await self._db(self.store.sync_set, acct, phase="ready", page_token="", backfill_floor_ts=floor, last_sync_ts=_iso(), last_error="")
        return {"mode": "resync" if resync else "initial", "new": new}

    async def _incremental(self, st: dict) -> dict:
        acct = self.account_id
        last = int(st["last_uid"] or 0)
        info = await self.imap.list_uids(after_uid=last)
        if info["uidvalidity"] != st["uidvalidity"]:
            log.info("imap UIDVALIDITY changed for %s; starting over", acct)
            return await self._initial(st, resync=True)
        fresh = [u for u in info["uids"] if u > last]          # `n:*` answers with the last message even when nothing is newer
        new: list[str] = []
        for i in range(0, len(fresh), self.chunk):
            rows = await self.imap.fetch_headers(fresh[i:i + self.chunk])
            new += await self._db(self.store.upsert_messages, acct, rows)
        await self._refresh_flags(int(self.clock()) - self.window_days * DAY)
        await self._db(self.store.sync_set, acct, last_uid=max([last, *fresh]), last_sync_ts=_iso(), last_error="")
        return {"mode": "incremental", "new": new}

    async def backfill(self, *, count: int = 50, until_ts: int = 0, max_pages: int = 20, on_page=None) -> dict:
        """Older mail: the next `count` uids below the lowest stored one, page after page, until `until_ts` or the start of the mailbox."""
        acct = self.account_id
        st = await self._db(self.store.sync_get, acct)
        if not st or st["phase"] != "ready":
            return {"added": 0, "floor_ts": int((st or {}).get("backfill_floor_ts") or 0), "complete": False, "pages": 0, "skipped": "not synced yet"}
        floor, added, pages = int(st["backfill_floor_ts"] or 0), 0, 0
        while pages < max_pages and floor > max(until_ts, 1):
            lowest = await self._db(self.store.min_uid, acct)
            info = await self.imap.list_uids(before_uid=lowest) if lowest else {"uids": []}
            older = sorted(info["uids"], reverse=True)[:count]
            pages += 1
            if not older:
                floor = 1
                break
            rows = await self.imap.fetch_headers(older)
            if until_ts > 1:
                kept = [r for r in rows if (r.get("date_ts") or 0) >= until_ts]
                cut = len(kept) < len(rows)
                rows = kept
            else:
                cut = False
            added += len(await self._db(self.store.upsert_messages, acct, rows))
            dated = [r["date_ts"] for r in rows if r.get("date_ts")]
            floor = (until_ts if cut else 1) if len(info["uids"]) <= count or cut else min([*dated, floor - 1]) if dated else floor - 1
            await self._db(self.store.sync_set, acct, backfill_floor_ts=floor)
            if on_page:
                on_page(added)
            if self.cancel and self.cancel():
                break
        return {"added": added, "floor_ts": floor, "complete": floor <= 1, "pages": pages}

    async def _refresh_flags(self, floor: int) -> None:
        acct = self.account_id
        have = await self._db(self.store.labels_since, acct, floor)
        if not have:
            return
        ids = sorted(int(i) for i in have)
        now = await self.imap.flags_for(ids[0], ids[-1])
        gone: list[str] = []
        for i in ids:
            labels = now.get(i)
            if labels is None or "TRASH" in labels:
                gone.append(str(i))
            elif labels != have[str(i)]:
                await self._db(self.store.set_fields, acct, str(i), labels=labels)
        if gone:
            await self._db(self.store.delete_messages, acct, gone)

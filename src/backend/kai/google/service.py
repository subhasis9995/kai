"""Composition + API for the Google connector (A-GO1, A-GO5). Lazy: nothing talks to Google until the user connects."""
import asyncio
import functools
import html
import logging
import re
import time
from types import SimpleNamespace

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from .. import aio
from ..errors import Validation
from .calendar import CalendarProvider
from .categorizer import _ALLOWED_BY_CAT, _CAT_LABELS, classify_emails_with_llm, suggest_reply_with_llm
from .gmail import GmailProvider
from .imap import ImapSmtpProvider, MailRouter
from .mailquery import MailFilter, count, period_after, search
from .mailquery import as_search_result as _search_row
from .mailquery import parse as parse_query
from .mailquery import rfc_date as _rfc_date
from .mailquery import sender as _sender
from .mailsem import MailSemantic
from .mailstore import MailStore
from .mailsyncsvc import MailSyncService
from .mailtriage import MailTriage
from .oauth import SCOPES, GoogleAuth
from .prefs import migrate_mail_keys, namespace_key
from .tasks import TasksProvider
from .tools import register_google_tools

log = logging.getLogger("kai.google.service")

TASKS_SYNC_SETTING = "google_tasks.sync_enabled"


_GRAMMAR = re.compile(r"(?:^|\s)-?(?:from|to|subject|after|before|newer_than|older_than|is|in|category|urgency|topic|account):\S", re.I)


def build_google(svc, endpoints=None, client=None) -> SimpleNamespace:
    h = svc.hands
    auth = GoogleAuth(svc.st, h.vault, svc.audit, h.reviews, endpoints=endpoints, client=client)
    gmail, cal, tasks = GmailProvider(auth), CalendarProvider(auth), TasksProvider(auth)

    def imap(cfg=None):
        return ImapSmtpProvider(cfg or svc.st.get_setting("mail.imap", {}) or {}, h.vault)
    mail = MailRouter(svc.st, gmail, imap, vault=h.vault)
    mail.migrate_keys()

    def _llm(tier="local"):
        brain = getattr(svc, "onebrain", None)
        if brain is not None:
            from ..onebrain.brain import BrainLLM  # noqa: PLC0415 - onebrain is constructed after google in services.py
            ctx = ("profile", "memory", "threads") if tier == "claude" else ()
            return BrainLLM(brain, "button", actor="user", tier=tier, context=ctx)
        return getattr(svc, "llm", None)

    def _tz() -> str:
        try:
            return getattr(svc.profile.get(), "timezone", "") or "UTC"
        except Exception:  # noqa: BLE001 - no profile yet
            return "UTC"

    mailstore = MailStore(svc.st)
    mailtriage = MailTriage(mailstore, functools.partial(_llm, "local"))
    mailsync = MailSyncService(mail, mailstore, mailtriage, settings=svc.st.get_setting)
    mailsync.tz = _tz
    mailsync._settings_store = svc.st
    mem = getattr(svc, "memory", None)
    mailsync.semantic = MailSemantic(mailstore, mem.embed) if mem is not None and getattr(mem, "embed", None) else None
    register_google_tools(h.registry, auth, mail, cal, getattr(svc, "computer", None),
                          documents=lambda: getattr(svc, "documents", None), local=lambda: mailsync)
    return SimpleNamespace(auth=auth, mail=mail, gmail=gmail, calendar=cal, tasks=tasks, st=svc.st,
                           vault=h.vault, reviews=h.reviews, llm_fn=_llm, triage_cache={},
                           mailstore=mailstore, mailtriage=mailtriage, mailsync=mailsync, tz=_tz)


class ClientBody(BaseModel):
    client_id: str
    client_secret: str = ""


class ImapBody(BaseModel):
    imap_host: str
    imap_port: int = 993
    smtp_host: str
    smtp_port: int = 465
    user: str
    password: str = ""
    from_name: str = ""
    drafts_folder: str = "Drafts"


class ProviderBody(BaseModel):
    provider: str


class ConnectBody(BaseModel):
    scopes: list[str] = ["mail.read", "calendar.read"]
    keep_existing: bool = False


class DisconnectBody(BaseModel):
    email: str | None = None



class AccountActiveBody(BaseModel):
    account_id: str


class MailActionBody(BaseModel):
    account_id: str = ""
    message_id: str
    action: str  # archive, delete, dismiss


class MailBatchActionBody(BaseModel):
    account_id: str = ""
    message_ids: list[str]
    action: str  # archive, delete, dismiss


class SuggestReplyBody(BaseModel):
    account_id: str = ""
    message_id: str = ""
    subject: str = ""
    from_addr: str = ""
    body: str = ""
    instruction: str = ""
    tone: str = "confirming"


class SendReplyBody(BaseModel):
    account_id: str = ""
    to: list[str]
    subject: str
    body: str
    thread_id: str = ""
    in_reply_to: str = ""
    save_draft_only: bool = False


class TasksSyncEnabledBody(BaseModel):
    enabled: bool


def _page(title: str, body: str) -> HTMLResponse:
    return HTMLResponse(f"<!doctype html><meta charset=utf-8><title>{html.escape(title)}</title>"
                        f"<body style='font:16px system-ui;max-width:32rem;margin:4rem auto;padding:0 1rem'>"
                        f"<h1>{html.escape(title)}</h1><p>{html.escape(body)}</p></body>")


def _triage_info(row: dict) -> dict:
    """The triage fields the Mail page shows, from the saved triage row."""
    t = row.get("triage") or {}
    cat = t.get("category") if t.get("category") in _CAT_LABELS else "ignore"
    extra = t.get("extra") or {}
    info = {"category": cat, "category_label": _CAT_LABELS[cat], "is_manager": bool(extra.get("is_manager")), "urgency": t.get("urgency") or "low",
            "attention_reason": t.get("reason") or "", "summary": t.get("summary") or "", "allowed_actions": _ALLOWED_BY_CAT[cat],
            "topics": t.get("topics") or [], "triage_source": t.get("source") or "rules"}
    if extra.get("action_needed"):
        info["action_needed"] = extra["action_needed"]
    return info


def make_google_api(g, audit) -> APIRouter:
    r = APIRouter()

    @r.get("/api/google/status")
    def status():
        s = g.auth.status()
        s["available_scopes"] = sorted(SCOPES)
        return s

    @r.put("/api/google/client")
    def set_client(b: ClientBody):
        g.auth.set_client(b.client_id, b.client_secret)
        return status()

    @r.post("/api/google/connect")
    def connect(b: ConnectBody, request: Request):
        redirect = f"{request.url.scheme}://{request.url.netloc}/api/google/callback"
        return {"url": g.auth.begin(b.scopes, redirect, keep_existing=b.keep_existing)}

    @r.get("/api/google/callback")
    async def callback(code: str = "", state: str = "", error: str = ""):
        if error:
            audit.record("user", "google.authorize.complete", "oauth", "denied", "POLICY_DENIED")
            return _page("Not connected", "Google sign-in was cancelled. You can close this tab and try again from Kai.")
        try:
            await g.auth.complete(code, state)
        except Exception as e:  # noqa: BLE001 - show a readable page instead of JSON in the user's browser tab
            msg = getattr(e, "message", None) or "Something went wrong. Try again from Kai."
            hint = getattr(e, "hint", None) or ""
            return _page("Could not connect", f"{msg} — {hint}" if hint else msg)
        return _page("Google connected", "You can close this tab and return to Kai.")

    @r.post("/api/google/disconnect")
    async def disconnect(b: DisconnectBody | None = None):
        if b and b.email:
            return await g.auth.disconnect(b.email)
        return await g.auth.disconnect()

    @r.post("/api/google/disconnect-all")
    async def disconnect_all():
        for acct in g.auth.accounts():
            try:
                await g.auth.disconnect(acct["email"])
            except Exception:  # noqa: S110 - best effort: the account is being removed anyway
                pass
        return g.auth.status()

    @r.post("/api/google/accounts/active")
    def set_active_google_account(b: AccountActiveBody):
        g.auth.set_active_email(b.account_id.removeprefix("google:"))
        return g.auth.status()


    @r.get("/api/mail/accounts")
    def get_accounts():
        return {
            "accounts": g.mail.list_accounts(),
            "active_account_id": g.mail.active_account_id(),
        }

    @r.post("/api/mail/accounts/active")
    def set_active_account(b: AccountActiveBody):
        g.mail.set_active_account(b.account_id)
        audit.record("user", "mail.account.active", b.account_id)
        return get_accounts()

    @r.post("/api/mail/accounts/connect-google")
    def connect_another_google(b: ConnectBody, request: Request):
        redirect = f"{request.url.scheme}://{request.url.netloc}/api/google/callback"
        return {"url": g.auth.begin(b.scopes, redirect, keep_existing=True)}

    @r.post("/api/mail/accounts/imap")
    def add_imap_account(b: ImapBody):
        for f in (b.imap_host, b.smtp_host):
            if not re.match(r"^[A-Za-z0-9.-]+$", f):
                raise Validation(f"not a valid host name: {f!r}")
        if not re.match(r"^[^@\s]+@[^@\s]+$", b.user):
            raise Validation("user must be your email address")
        pw_handle = f"vault:imap-password:{b.user}"
        if b.password:
            g.vault.put(f"imap-password:{b.user}", b.password)
            g.vault.put("imap-password", b.password)
        elif not g.vault.has(pw_handle) and not g.vault.has("vault:imap-password"):
            raise Validation("an app password is required")

        cfg = {**b.model_dump(exclude={"password"}), "id": f"imap:{b.user}", "password_handle": pw_handle}
        cur_list = g.st.get_setting("mail.imap_accounts", []) or []
        filtered = [x for x in cur_list if x.get("user") != b.user and x.get("id") != f"imap:{b.user}"]
        filtered.append(cfg)
        g.st.set_setting("mail.imap_accounts", filtered)
        g.st.set_setting("mail.imap", cfg)
        if not g.mail.active_account_id():
            g.mail.set_active_account(f"imap:{b.user}")
        audit.record("user", "mail.imap.add", b.user.split("@")[-1][:40])
        return get_accounts()

    @r.patch("/api/mail/accounts/{account_id:path}/prefs")
    def patch_mail_account_prefs(account_id: str, body: dict):
        prefs = g.mail.set_account_prefs(account_id, body)
        audit.record("user", "mail.account.prefs", account_id)
        return {"account_id": account_id, "prefs": prefs, "accounts": g.mail.list_accounts()}

    @r.delete("/api/mail/accounts/{account_id:path}")
    async def delete_mail_account(account_id: str):
        if account_id.startswith("google:"):
            email = account_id.split("google:", 1)[1]
            await g.auth.disconnect(email)
        elif account_id.startswith("imap:"):
            user = account_id.split("imap:", 1)[1]
            cur_list = g.st.get_setting("mail.imap_accounts", []) or []
            filtered = [x for x in cur_list if x.get("user") != user and x.get("id") != account_id]
            g.st.set_setting("mail.imap_accounts", filtered)
            legacy = g.st.get_setting("mail.imap", {}) or {}
            if legacy.get("user") == user:
                g.st.delete_setting("mail.imap")
            if g.vault.has(f"vault:imap-password:{user}"):
                g.vault.delete(f"vault:imap-password:{user}")
            if g.reviews:
                g.reviews.invalidate_account(f"imap:{user}")
            if g.mail.active_account_id() == account_id:
                rem = g.mail.list_accounts()
                if rem:
                    g.mail.set_active_account(rem[0]["id"])
                else:
                    g.st.delete_setting("mail.active_account")
        if getattr(g, "mailstore", None) is not None:
            await aio.run_blocking(g.mailstore.delete_account, account_id)       # its stored mail, triage and cursor go too
        audit.record("user", "mail.account.delete", account_id)
        return get_accounts()

    _bg: set = set()

    def _use_store(account_ids: list[str]) -> bool:
        ms = getattr(g, "mailsync", None)
        return ms is not None and bool(account_ids) and all(ms.capable(a) for a in account_ids)

    async def _safe_sync(aid: str) -> None:
        try:
            await g.mailsync.sync(aid)
        except Exception as e:  # noqa: BLE001 - the error is kept in mail_sync.last_error for the page to show
            log.warning("background mail sync failed for %s: %s", aid, e)

    async def _ensure_synced(ids: list[str], refresh: bool) -> dict[str, str]:
        """A mailbox that was never synced starts in the background (the page shows what is stored meanwhile); `refresh` waits."""
        errors: dict[str, str] = {}
        for aid in ids:
            if refresh:
                try:
                    await g.mailsync.sync(aid)
                except Exception as e:  # noqa: BLE001
                    errors[aid] = str(e)[:200]
            elif g.mailstore.sync_get(aid) is None:
                t = asyncio.get_running_loop().create_task(_safe_sync(aid))
                _bg.add(t)
                t.add_done_callback(_bg.discard)
        return errors

    def _local_filter(ids: list[str], period: str, q: str = "") -> MailFilter:
        tz = g.tz() if callable(getattr(g, "tz", None)) else "UTC"
        if q.strip():
            f = parse_query(q, now=int(time.time()), tz=tz)         # the query's own dates and filters replace the period
            f.accounts = ids
            return f
        return MailFilter(accounts=ids, inbox=True, after=period_after(period, int(time.time()), tz))

    def _apply_local(acct: str, message_ids: list[str], action: str) -> None:
        """Mirror a Dismiss / Archive / Delete into the local store first (so the page never shows it again), then the provider is told."""
        ms = getattr(g, "mailstore", None)
        if ms is None:
            return
        for mid in message_ids:
            row = ms.get(acct, mid)
            if row is None:
                continue
            fields = {"dismissed": 1}
            if action in ("archive", "delete"):
                fields["labels"] = [x for x in row["labels"] if x != "INBOX"]
            ms.set_fields(acct, mid, **fields)

    @r.post("/api/mail/sync")
    async def mail_sync(b: dict | None = None):
        """Sync now: every mailbox, or `{"account_id": ...}` for one. Returns what each did (mode, number of new messages) or its error."""
        if getattr(g, "mailsync", None) is None:
            raise Validation("mail sync is not available")
        res = await g.mailsync.sync_all(str((b or {}).get("account_id") or ""))
        return {"results": res, **g.mailsync.states()}

    @r.post("/api/mail/load-older")
    async def mail_load_older(b: dict | None = None):
        """Fetch one more stretch of older mail into the local copy. `{"account_id": ..., "days": N}`: back N days from now
        (default: 50 more messages per mailbox). Returns per mailbox {added, floor_ts, complete}."""
        if getattr(g, "mailsync", None) is None:
            raise Validation("mail sync is not available")
        body = b or {}
        until = int(time.time()) - int(body["days"]) * 86400 if body.get("days") else None
        only = str(body.get("account_id") or "")
        out: dict = {}
        for a in g.mail.list_accounts():
            aid = a["id"]
            if (only and aid != only) or not g.mailsync.capable(aid):
                continue
            try:
                out[aid] = await g.mailsync.backfill(aid, until_ts=until, max_pages=1 if until is None else 20)
            except Exception as e:  # noqa: BLE001
                out[aid] = {"error": str(e)[:200]}
        return {"results": out, **g.mailsync.states()}

    @r.get("/api/mail/sync-state")
    def mail_sync_state():
        if getattr(g, "mailsync", None) is None:
            return {"accounts": [], "queued_triage": 0}
        return g.mailsync.states()

    @r.get("/api/mail/unified")
    async def mail_unified(scope: str = "all", q: str = "", period: str = "today", limit: int = 25):
        if not q.strip():
            all_accts = g.mail.list_accounts()
            ids = [a["id"] for a in all_accts if scope in ("", "all") or a["id"] == scope]
            if _use_store(ids):
                await _ensure_synced(ids, False)
                flt = _local_filter(ids, period)
                by_id = {a["id"]: a for a in all_accts}
                unread = {a["id"]: 0 for a in all_accts}
                for a in all_accts:
                    unread[a["id"]] = count(g.mailstore, MailFilter(accounts=[a["id"]], inbox=True, unread=True))["total"]
                merged = [{**_search_row(m), "account": m["account_id"], "account_label": (by_id.get(m["account_id"]) or {}).get("label") or
                           (by_id.get(m["account_id"]) or {}).get("email") or m["account_id"],
                           "account_color": (by_id.get(m["account_id"]) or {}).get("color") or ""}
                          for m in search(g.mailstore, flt, limit=min(limit, 50))]
                return {"scope": scope or "all", "accounts": all_accts, "unread_counts": unread, "messages": merged}
        query = q.strip()
        if not query:
            if period == "2d":
                query = "newer_than:2d in:inbox"
            elif period == "7d":
                query = "newer_than:7d in:inbox"
            else:
                query = "in:inbox"

        accts = g.mail.list_accounts()
        targets = accts if scope in ("", "all") else [a for a in accts if a["id"] == scope]
        merged: list[dict] = []
        unread_counts: dict[str, int] = {a["id"]: 0 for a in accts}

        for a in accts:
            aid = a["id"]
            if targets and a not in targets:
                continue
            try:
                rows = await g.mail.search(query, limit=min(limit, 25), account_id=aid)
            except Exception as e:  # noqa: BLE001
                log.warning("mail_unified search failed for %s: %s", aid, e)
                rows = []
            lbl = a.get("label") or a.get("name") or a.get("email") or aid
            color = a.get("color") or ""
            for m in rows:
                labels = m.get("labels") or []
                if "UNREAD" in labels:
                    unread_counts[aid] = unread_counts.get(aid, 0) + 1
                merged.append({
                    **m,
                    "account": aid,
                    "account_label": lbl,
                    "account_color": color,
                })

        merged.sort(key=lambda m: str(m.get("date") or ""), reverse=True)
        return {
            "scope": scope or "all",
            "accounts": accts,
            "unread_counts": unread_counts,
            "messages": merged[:min(limit, 50)],
        }

    @r.get("/api/mail/categorized")
    async def mail_categorized(account_id: str = "", period: str = "today", q: str = "", refresh: bool = False,
                               limit: int = 50, before_ts: int | None = None):
        if not q.strip() or _GRAMMAR.search(q):
            all_accts = g.mail.list_accounts()
            ids = [a["id"] for a in all_accts] if account_id == "all" else [account_id or g.mail.active_account_id()]
            if _use_store(ids):
                errors = await _ensure_synced(ids, refresh)
                flt = _local_filter(ids, period, q)
                limit = max(1, min(limit, 200))
                rows = search(g.mailstore, flt, limit=limit + 1, before_ts=before_ts)
                by_id = {a["id"]: a for a in all_accts}
                mig = migrate_mail_keys(g.st, ids[0])
                legacy_dismissed = set(mig["dismissed"])        # dismissals made before mail was stored locally
                items = []
                for m in rows[:limit]:
                    if namespace_key(m["account_id"], m["msg_id"]) in legacy_dismissed:
                        continue
                    a_info = by_id.get(m["account_id"], {})
                    items.append({"id": m["msg_id"], "thread_id": m["thread_id"] or m["msg_id"], "account": m["account_id"],
                                  "account_label": a_info.get("label") or a_info.get("name") or a_info.get("email") or m["account_id"],
                                  "account_color": a_info.get("color") or "", "from": _sender(m), "to": m["to_addr"],
                                  "subject": m["subject"] or "(no subject)", "date": _rfc_date(m["date_ts"]), "date_ts": m["date_ts"],
                                  "snippet": m["snippet"], "body": "", "unread": bool(m["unread"]), **_triage_info(m)})
                states = g.mailsync.states()
                return {"account": next((a for a in all_accts if a["id"] == ids[0]), None) or (all_accts[0] if all_accts else None),
                        "counts": count(g.mailstore, flt), "items": items, "has_more": len(rows) > limit,
                        "sync": {"accounts": [x for x in states["accounts"] if x["account"] in ids], "queued_triage": states["queued_triage"],
                                 "errors": errors}}
        query = q.strip()
        if not query:
            if period == "2d":
                query = "newer_than:2d in:inbox"
            elif period == "7d":
                query = "newer_than:7d in:inbox"
            else:
                query = "in:inbox"

        all_accts = g.mail.list_accounts()
        acct_map = {a["id"]: a for a in all_accts}
        if account_id == "all" and all_accts:
            raw_msgs = []
            for a in all_accts:
                aid = a["id"]
                try:
                    rows = await g.mail.search(query, limit=25, account_id=aid)
                    raw_msgs.extend({**m, "_account": aid} for m in rows)
                except Exception as e:  # noqa: BLE001
                    log.warning("mail.search failed for %s (%r): %s", aid, query, e)
        else:
            try:
                raw_msgs = await g.mail.search(query, limit=25, account_id=account_id or None)
            except Exception as e:
                log.warning("mail.search failed for query %r: %s", query, e)
                raw_msgs = []

            if period == "today" and len(raw_msgs) < 3 and not q:
                try:
                    fallback_msgs = await g.mail.search("newer_than:2d in:inbox", limit=25, account_id=account_id or None)
                    if fallback_msgs:
                        raw_msgs = fallback_msgs
                except Exception as e:
                    log.warning("mail.search fallback failed: %s", e)

        default_acct = ("" if account_id == "all" else account_id) or g.mail.active_account_id()
        mig = migrate_mail_keys(g.st, default_acct)
        dismissed = set(mig["dismissed"])
        visible_msgs = []
        for m in raw_msgs:
            mid = str(m.get("id") or "")
            item_acct = m.get("_account") or default_acct
            if namespace_key(item_acct, mid) in dismissed or (not item_acct and mid in dismissed):
                continue
            visible_msgs.append({**m, "_account": item_acct})

        llm_fn = getattr(g, "llm_fn", None)
        llm = llm_fn("local") if callable(llm_fn) else None
        cats = await classify_emails_with_llm(visible_msgs, llm=llm, cache=getattr(g, "triage_cache", None))

        items = []
        counts = {"total": 0, "needs_reply": 0, "promotional": 0, "no_reply": 0, "ignore": 0}
        for m, cat_info in zip(visible_msgs, cats, strict=True):
            mid = str(m.get("id") or "")
            item_acct = m["_account"]
            c = cat_info["category"]
            counts["total"] += 1
            counts[c] = counts.get(c, 0) + 1
            a_info = acct_map.get(item_acct, {})
            items.append({
                "id": mid,
                "thread_id": str(m.get("thread_id") or mid),
                "account": item_acct,
                "account_label": a_info.get("label") or a_info.get("name") or a_info.get("email") or item_acct,
                "account_color": a_info.get("color") or "",
                "from": str(m.get("from") or ""),
                "to": str(m.get("to") or ""),
                "subject": str(m.get("subject") or "(no subject)"),
                "date": str(m.get("date") or ""),
                "snippet": str(m.get("snippet") or ""),
                "body": str(m.get("body") or ""),
                **cat_info,
            })

        active_id = default_acct
        curr_acct = next((a for a in all_accts if a["id"] == active_id), None) or (all_accts[0] if all_accts else None)

        return {
            "account": curr_acct,
            "counts": counts,
            "items": items,
        }

    @r.post("/api/mail/action")
    async def mail_action(b: MailActionBody):
        # Always record in mail.dismissed so immediate re-queries don't show the archived/deleted email
        acct = b.account_id or g.mail.active_account_id()
        cur = migrate_mail_keys(g.st, acct)["dismissed"]
        g.st.set_setting("mail.dismissed", list(set(cur + [namespace_key(acct, b.message_id)]))[-500:])
        _apply_local(acct, [b.message_id], b.action)

        if b.action == "dismiss":
            return {"ok": True, "action": "dismiss", "id": b.message_id}
        if b.action == "archive":
            await g.mail.modify_labels(b.message_id, remove=["INBOX"], account_id=b.account_id or None)
            return {"ok": True, "action": "archive", "id": b.message_id}
        if b.action == "delete":
            try:
                await g.mail.modify_labels(b.message_id, add=["TRASH"], remove=["INBOX"], account_id=b.account_id or None)
            except Exception:
                await g.mail.modify_labels(b.message_id, remove=["INBOX"], account_id=b.account_id or None)
            return {"ok": True, "action": "delete", "id": b.message_id}
        raise Validation(f"unknown action: {b.action}")

    @r.post("/api/mail/batch-action")
    async def mail_batch_action(b: MailBatchActionBody):
        acct = b.account_id or g.mail.active_account_id()
        cur = migrate_mail_keys(g.st, acct)["dismissed"]
        namespaced = [namespace_key(acct, mid) for mid in b.message_ids]
        g.st.set_setting("mail.dismissed", list(set(cur + namespaced))[-500:])
        _apply_local(acct, list(b.message_ids), b.action)

        done = []
        for mid in b.message_ids:
            try:
                if b.action == "archive":
                    await g.mail.modify_labels(mid, remove=["INBOX"], account_id=b.account_id or None)
                    done.append(mid)
                elif b.action == "delete":
                    try:
                        await g.mail.modify_labels(mid, add=["TRASH"], remove=["INBOX"], account_id=b.account_id or None)
                    except Exception:
                        await g.mail.modify_labels(mid, remove=["INBOX"], account_id=b.account_id or None)
                    done.append(mid)
                elif b.action == "dismiss":
                    done.append(mid)
            except Exception:  # noqa: S110 - one message failing must not stop the rest of the batch
                pass
        return {"ok": True, "action": b.action, "count": len(done), "ids": done}

    @r.post("/api/mail/suggest-reply")
    async def mail_suggest_reply(b: SuggestReplyBody):
        user_name = ""
        try:
            ident = g.st.get_setting("user.name") or g.st.get_setting("identity.name")
            if ident:
                user_name = str(ident)
        except Exception:  # noqa: S110 - the name only personalises the draft
            pass
        llm_fn = getattr(g, "llm_fn", None)
        llm = llm_fn("claude") if callable(llm_fn) else None
        res = await suggest_reply_with_llm(
            from_addr=b.from_addr,
            subject=b.subject,
            body=b.body,
            instruction=b.instruction,
            tone=b.tone,
            user_name=user_name,
            llm=llm,
        )
        if b.account_id:
            accts = {a["id"]: a for a in g.mail.list_accounts()}
            a = accts.get(b.account_id, {})
            res["account_id"] = b.account_id
            res["from_label"] = a.get("label") or a.get("name") or a.get("email") or b.account_id
        return res

    @r.post("/api/mail/send-reply")
    async def mail_send_reply(b: SendReplyBody):
        if not b.to:
            raise Validation("recipient address is required")
        if not b.subject:
            raise Validation("subject is required")
        if b.save_draft_only:
            res = await g.mail.create_draft(
                to=b.to,
                subject=b.subject,
                body=b.body,
                thread_id=b.thread_id,
                in_reply_to=b.in_reply_to,
                account_id=b.account_id or None,
            )
            audit.record("user", "mail.reply.draft", b.to[0][:40])
            return {"ok": True, "draft": True, **res}
        else:
            res = await g.mail.send(
                to=b.to,
                subject=b.subject,
                body=b.body,
                thread_id=b.thread_id,
                in_reply_to=b.in_reply_to,
                account_id=b.account_id or None,
            )
            if b.thread_id:
                acct = b.account_id or g.mail.active_account_id()
                cur = migrate_mail_keys(g.st, acct)["dismissed"]
                g.st.set_setting("mail.dismissed", list(set(cur + [namespace_key(acct, b.thread_id)]))[-500:])
            audit.record("user", "mail.reply.send", b.to[0][:40])
            return {"ok": True, "sent": True, **res}

    @r.get("/api/mail/status")
    def mail_status():
        cfg = g.st.get_setting("mail.imap", {}) or {}
        return {"provider": g.mail.kind(), "account": g.mail.account_id(),
                "imap": {k: v for k, v in cfg.items() if k != "password_handle"}, "gmail": g.auth.status()}

    @r.put("/api/mail/provider")
    def set_provider(b: ProviderBody):
        if b.provider not in ("gmail", "imap"):
            raise Validation("provider must be gmail or imap")
        g.st.set_setting("mail.provider", b.provider)
        audit.record("user", "mail.provider", b.provider)
        return mail_status()

    @r.put("/api/mail/imap")
    def set_imap(b: ImapBody):
        for f in (b.imap_host, b.smtp_host):
            if not re.match(r"^[A-Za-z0-9.-]+$", f):
                raise Validation(f"not a valid host name: {f!r}")
        if not re.match(r"^[^@\s]+@[^@\s]+$", b.user):
            raise Validation("user must be your email address")
        cfg = {**b.model_dump(exclude={"password"}), "password_handle": "vault:imap-password"}
        if b.password:
            g.vault.put("imap-password", b.password)
        elif not g.vault.has("vault:imap-password"):
            raise Validation("an app password is required")
        g.st.set_setting("mail.imap", cfg)
        if not g.auth.account_id():          # no Gmail connected: the new mailbox becomes the active one
            g.st.set_setting("mail.provider", "imap")
        audit.record("user", "mail.imap.set", b.user.split("@")[-1][:40])
        return mail_status()

    @r.delete("/api/mail/imap")
    def clear_imap():
        user = (g.st.get_setting("mail.imap", {}) or {}).get("user", "")
        g.st.delete_setting("mail.imap")
        if g.vault.has("vault:imap-password"):
            g.vault.delete("vault:imap-password")
        if user:
            g.reviews.invalidate_account(f"imap:{user}")
        audit.record("user", "mail.imap.clear", "")
        return mail_status()

    @r.get("/api/google/mail")
    async def mail_search(q: str = "in:inbox", limit: int = 15, account_id: str = ""):
        if account_id == "all":
            merged = []
            for a in g.mail.list_accounts():
                try:
                    rows = await g.mail.search(q, min(limit, 25), account_id=a["id"])
                    merged.extend({**m, "account": a["id"]} for m in rows)
                except Exception as e:  # noqa: BLE001
                    log.warning("google/mail search failed for %s: %s", a["id"], e)
            return {"messages": merged[:min(limit, 25)]}
        return {"messages": await g.mail.search(q, min(limit, 25), account_id=account_id or None)}

    @r.get("/api/google/mail/threads/{tid}")
    async def thread(tid: str, account_id: str = ""):
        return {"messages": await g.mail.get_thread(tid, account_id=account_id or None)}

    @r.get("/api/google/calendar")
    async def events(start: str, end: str):
        if not start or not end:
            raise Validation("start and end are required")
        return {"events": await g.calendar.list_events(start, end)}

    @r.get("/api/google/tasks/status")
    def tasks_status():
        """Whether the Tasks scope is connected AND whether automatic two-way sync is turned on - two separate
        toggles by design (C-U5): a user may connect the permission but not want a background sync job running,
        and can still press "Sync now" (manual trigger, `/api/todo/google-sync`) either way."""
        return {"connected": g.auth.has_scope("tasks"), "sync_enabled": bool(g.st.get_setting(TASKS_SYNC_SETTING, False))}

    @r.put("/api/google/tasks/sync-enabled")
    def set_tasks_sync_enabled(b: TasksSyncEnabledBody):
        g.st.set_setting(TASKS_SYNC_SETTING, bool(b.enabled))
        audit.record("user", "google_tasks.sync_enabled", str(bool(b.enabled)))
        return tasks_status()

    return r

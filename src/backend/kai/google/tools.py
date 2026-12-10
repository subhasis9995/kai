"""Mail + calendar tools (A-GO2/GO3). Reading is free but its output is Untrusted (it taints the run); anything that
sends or changes the outside world is WRITE_EXTERNAL and always goes through a review bound to the connected account.
Reviews show exact recipients / a before-after diff, and calendar changes are guarded by the etag the user approved."""
import asyncio
import email.utils
import logging
import re
import time

from pydantic import BaseModel, Field

from .. import aio
from ..errors import AuthRequired, Validation
from ..tools_registry import Done, Risk, Tool, ToolRegistry, Untrusted
from . import calendar as cal
from .mailquery import as_search_result, parse
from .mailquery import search as mail_query

log = logging.getLogger("kai.google.tools")


class Search(BaseModel):
    query: str = Field(max_length=300)
    limit: int = Field(10, ge=1, le=25)
    account_id: str = ""


class Thread(BaseModel):
    thread_id: str = Field(min_length=1, max_length=100)
    account_id: str = ""


class Attach(BaseModel):
    message_id: str
    attachment_id: str
    path: str = ""          # empty = save into Documents; a path saves into the agent workspace
    filename: str = ""      # the attachment's file name as listed in the thread
    account_id: str = ""


class Draft(BaseModel):
    to: list[str]
    subject: str = Field(max_length=300)
    body: str = Field(max_length=50_000)
    cc: list[str] = []
    thread_id: str = ""
    in_reply_to: str = ""
    references: str = ""
    attachment_doc_ids: list[str] = []      # stored documents to attach (by id)
    account_id: str = ""
    allow_cross_mailbox: bool = False


class Send(Draft):
    bcc: list[str] = []


class Label(BaseModel):
    message_id: str
    add: list[str] = []
    remove: list[str] = []
    account_id: str = ""


class CalList(BaseModel):
    start: str
    end: str


class CalFree(BaseModel):
    day: str
    tz: str = "UTC"
    duration_min: int = Field(30, ge=5, le=480)


class CalCreate(BaseModel):
    summary: str
    start: str
    end: str
    tz: str = "UTC"
    attendees: list[str] = []
    description: str = ""
    location: str = ""
    recurrence: list[str] = []


class CalUpdate(BaseModel):
    event_id: str
    changes: dict
    tz: str = "UTC"
    scope: str = "this"
    etag: str = ""


class CalDelete(BaseModel):
    event_id: str
    scope: str = "this"
    etag: str = ""


def _short(s, n=200):
    s = (s or "").replace("\n", " ")
    return s if len(s) <= n else s[:n] + "…"


def fmt_thread(msgs: list[dict]) -> str:
    out = []
    for m in msgs:
        atts = ", ".join(f"{a['filename']} ({a['id']})" for a in m["attachments"])
        out.append(f"[{m['id']}] {m['date']} From: {m['from']} To: {m['to']} Subject: {m['subject']}\n{m['body']}" +
                   (f"\nAttachments: {atts}" if atts else ""))
    return "\n---\n".join(out)


def register_google_tools(reg: ToolRegistry, auth, mail, calendar, computer=None, documents=lambda: None, local=lambda: None) -> list[str]:
    def connected(_args=None):
        if not auth.account_id():
            raise AuthRequired("Google is not connected", "Connect it in Settings > Connectors > Google")
        return _args

    def prepared(a):
        connected()
        return a

    thread_accounts: dict[str, str] = {}

    def _connected_accounts() -> list[dict]:
        if hasattr(mail, "list_accounts"):
            return mail.list_accounts()
        aid = mail.account_id()
        return [{"id": aid, "email": str(aid).partition(":")[2], "name": aid, "label": ""}] if aid else []

    def _acct_label(account_id: str) -> str:
        for x in _connected_accounts():
            if x["id"] == account_id:
                return x.get("label") or x.get("name") or x.get("email") or account_id
        return account_id or {"gmail": "Gmail", "imap": "your mail account"}.get(mail.kind(), "your mail account")

    def _effective_account(a: dict | None) -> str:
        aid = (a or {}).get("account_id") or ""
        if aid:
            return aid
        tid = (a or {}).get("thread_id") or ""
        if tid and tid in thread_accounts:
            return thread_accounts[tid]
        return mail.default_sender_id() if hasattr(mail, "default_sender_id") else (mail.account_id() or "")

    def mail_ready(a, required: str = "read"):
        accts = _connected_accounts()
        if not accts:
            raise AuthRequired("No mail account is connected", "Connect Gmail or add an IMAP mailbox in Settings > Connectors")
        aid = (a or {}).get("account_id") or ""
        if aid:
            if aid not in {x["id"] for x in accts}:
                raise Validation(f"unknown or disconnected mailbox: {aid}")
            if hasattr(mail, "can_access") and not mail.can_access(aid, required):
                raise Validation(f"mailbox {aid} does not allow {required} access")
        elif required != "read":
            eff = _effective_account(a)
            if eff and hasattr(mail, "can_access") and not mail.can_access(eff, required):
                raise Validation(f"mailbox {eff} does not allow {required} access")
        return a

    def reply_ready(a, required: str = "send"):
        """A reply in a thread that goes only to the user's own address is a misread To: header (live: a local model answered the bank's
        mail to the user). Sent back to the model as a validation error, never silently re-addressed; a note to self has no thread."""
        mail_ready(a, required=required)
        tid = a.get("thread_id") or ""
        if tid and tid in thread_accounts:
            origin = thread_accounts[tid]
            if a.get("account_id") and a["account_id"] != origin and not a.get("allow_cross_mailbox"):
                raise Validation(f"thread {tid} arrived in {origin}, not {a['account_id']}; set allow_cross_mailbox=True to send from another mailbox")
            if not a.get("account_id"):
                a["account_id"] = origin
        own_addrs = {x["email"].strip().lower() for x in _connected_accounts() if x.get("email")}
        cur_own = str(mail.account_id() or "").partition(":")[2].strip().lower()
        if cur_own:
            own_addrs.add(cur_own)
        rcpt = [str(x).strip().lower() for x in [*(a.get("to") or []), *(a.get("cc") or [])]]
        if tid and own_addrs and rcpt and all(any(own in r for own in own_addrs) for r in rcpt):
            raise Validation("this reply is addressed to the user's own address; a reply goes to the other person: "
                             "put the From address of the mail you are answering in `to`")
        return a

    account = lambda a: auth.account_id()  # noqa: E731

    def mail_account(a):
        aid = _effective_account(a)
        if not aid:
            return ""
        if hasattr(mail, "list_accounts") and aid not in {x["id"] for x in mail.list_accounts()}:
            return ""
        return aid

    # ---- mail (read)
    async def _search_one(query: str, limit: int, aid: str | None) -> tuple[list[dict], str]:
        rows, note = await mail.search(query, limit, account_id=aid), ""
        # a small model adds invented operators (from:<guessed domain>, date:today): retry with their words, then without guessed addresses
        for keep in (("from", "to", "subject"), ("subject",)):
            if rows:
                break
            words = [w.partition(":")[2] if ":" in w else w for w in str(query).split() if ":" not in w or w.split(":", 1)[0].lower() in keep]
            plain = " ".join(w.strip("'\"") for w in words if w.strip("'\""))   # from:bank subject:'card' date:... -> "bank card"
            if plain and plain != query:
                rows = await mail.search(plain, limit, account_id=aid)
                note = f"(no exact match for {query!r}; showing matches for {plain!r})\n" if rows else ""
        return rows, note

    def _ts(r: dict) -> int:
        if r.get("date_ts"):
            return int(r["date_ts"])
        try:
            return int(email.utils.parsedate_to_datetime(str(r.get("date") or "")).timestamp())
        except (TypeError, ValueError):
            return 0

    async def _search_any(query: str, limit: int, aid: str | None) -> tuple[list[dict], str]:
        """The local copy answers what it fully covers; older ranges, and undated queries it cannot fill, go to the provider too."""
        sync = local()
        st = sync.store.sync_get(aid) if sync is not None and aid and sync.capable(aid) else None
        if not st or st["phase"] != "ready":
            return await _search_one(query, limit, aid)
        tz = sync.tz() if callable(getattr(sync, "tz", None)) else "UTC"
        flt = parse(query, now=int(time.time()), tz=tz)
        flt.accounts = [aid]
        floor = int(st["backfill_floor_ts"] or 0)
        older = (flt.after is not None and flt.after < floor) or (flt.before is not None and flt.before <= floor)
        if older:
            return await _search_one(query, limit, aid)
        sem = getattr(sync, "semantic", None)
        if flt.about and sem is not None:                              # meaning-based: take the filtered candidates, rank by closeness
            cand = await aio.run_blocking(mail_query, sync.store, flt, limit=200)
            return [as_search_result(r) for r in await sem.rank(" ".join(flt.about), cand, limit)], ""
        rows = [as_search_result(r) for r in await aio.run_blocking(mail_query, sync.store, flt, limit=limit)]
        if flt.after is not None or len(rows) >= limit:
            return rows, ""
        live, note = await _search_one(query, limit, aid)                  # undated and not enough locally: older mail may match
        have = {r["id"] for r in rows}
        return [*rows, *[r for r in live if r["id"] not in have]][:limit], note

    @aio.dual
    async def mail_search(query, limit=10, account_id=""):
        if account_id:
            targets = [account_id]
        else:
            accts = _connected_accounts()
            targets = [x["id"] for x in accts if not hasattr(mail, "can_access") or mail.can_access(x["id"], "read")]
            if not targets:
                raise Validation("no mailboxes allow read access")

        results = await asyncio.gather(*(_search_any(query, limit, aid) for aid in targets), return_exceptions=True)
        merged: list[dict] = []
        notes: list[str] = []
        for aid, res in zip(targets, results, strict=True):
            if isinstance(res, Exception):
                log.warning("mail_search failed for %s: %s", aid, res)
                continue
            rows, note = res
            if note and note not in notes:
                notes.append(note)
            lbl = _acct_label(aid)
            for r in rows:
                item = {**r, "account": aid, "account_label": lbl}
                if r.get("thread_id"):
                    thread_accounts[str(r["thread_id"])] = aid
                merged.append(item)
        merged.sort(key=_ts, reverse=True)
        merged = merged[:limit]
        note_prefix = "".join(notes)
        text = note_prefix + "\n".join(
            f"[{r['account_label']}] [{r['id']}] thread={r['thread_id']} {r['date']} From: {r['from']} Subject: {r['subject']} | Preview: {_short(r['snippet'], 100)}"
            for r in merged
        ) or "no matching messages"
        return Untrusted("mail", text, data=merged)

    @aio.dual
    async def mail_read_thread(thread_id, account_id=""):
        eff = account_id or thread_accounts.get(str(thread_id), "")
        msgs = await mail.get_thread(thread_id, account_id=eff or None)
        resolved = eff or mail_account({})
        if resolved:
            thread_accounts[str(thread_id)] = resolved
        tagged = [{**m, "account": resolved, "account_label": _acct_label(resolved)} for m in msgs]
        return Untrusted("mail", fmt_thread(tagged), data=tagged)

    @aio.dual
    async def mail_save_attachment(message_id, attachment_id, path="", filename="", account_id=""):
        data = await mail.attachment(message_id, attachment_id, account_id=account_id or None)
        d = documents()
        if d is not None and not path:      # default: Documents (searchable, viewable); a path saves into the workspace
            doc = d.add(filename or f"{message_id}-{attachment_id[:8]}.pdf", data, source="mail", source_ref=message_id)
            return f"saved as document {doc['id']} ({doc['name']}, {len(data)} bytes)"
        if computer is None:
            raise Validation("the agent workspace is not available")
        name = path or f"mail/{message_id}-{attachment_id[:8]}.bin"
        await aio.run_blocking(computer.ws.write_bytes, name, data)
        return f"saved {len(data)} bytes to workspace:{name}"

    def _attachments(ids):
        d = documents()
        out = []
        for i in ids or []:
            if d is None:
                raise Validation("documents are not available")
            doc = d.get(i)
            out.append({"filename": doc["name"], "mime": doc["mime"], "data": d.read_bytes(i)})
        return out

    # ---- mail (write)
    @aio.dual
    async def mail_draft(to, subject, body, cc=(), thread_id="", in_reply_to="", references="", attachment_doc_ids=(),
                         account_id="", allow_cross_mailbox=False):
        eff = account_id or mail_account({"thread_id": thread_id})
        d = await mail.create_draft(to, subject, body, cc=cc, thread_id=thread_id, in_reply_to=in_reply_to, references=references,
                                      attachments=_attachments(attachment_doc_ids), account_id=eff or None)
        label = _acct_label(eff)
        return Done(f"draft {d['draft_id']} saved in Drafts of {label} (not sent)", {"draft_id": d["draft_id"], "account_id": eff})

    @aio.dual
    async def mail_send(to, subject, body, cc=(), bcc=(), thread_id="", in_reply_to="", references="", attachment_doc_ids=(),
                        account_id="", allow_cross_mailbox=False):
        eff = account_id or mail_account({"thread_id": thread_id})
        r = await mail.send(to, subject, body, cc=cc, bcc=bcc, thread_id=thread_id, in_reply_to=in_reply_to, references=references,
                            attachments=_attachments(attachment_doc_ids), account_id=eff or None)
        label = _acct_label(eff)
        return f"sent message {r['message_id']} from {label} in thread {r['thread_id']}"

    @aio.dual
    async def mail_label(message_id, add=(), remove=(), account_id=""):
        await mail.modify_labels(message_id, add, remove, account_id=account_id or None)
        return "labels updated"

    def send_preview(a):
        eff = _effective_account(a)
        from_part = f"From: {_acct_label(eff)} | " if eff else ""
        to = ", ".join(a.get("to", [])) or "?"
        extra = (f" | Cc: {', '.join(a['cc'])}" if a.get("cc") else "") + (f" | Bcc: {', '.join(a['bcc'])}" if a.get("bcc") else "")
        att = f" | Attachments: {len(a['attachment_doc_ids'])}" if a.get("attachment_doc_ids") else ""
        return _short(f"{from_part}To: {to}{extra}{att} | Subject: {a.get('subject', '')} | {a.get('body', '')}", 290)

    # ---- calendar
    @aio.dual
    async def cal_list(start, end):
        if str(end)[:19] <= str(start)[:19] and re.match(r"\d{4}-\d\d-\d\d", str(start)) and re.match(r"\d{4}-\d\d-\d\d", str(end)):
            raise Validation(f"end {end} is before start {start}: check the dates")   # live: a typo'd month read as 'no events'
        rows = await calendar.list_events(start, end)
        text = "\n".join(f"[{r['id']}] {r['start'].get('dateTime') or r['start'].get('date')} → {r['end'].get('dateTime') or r['end'].get('date')} {r['summary']}"
                         + (f" @ {r['location']}" if r["location"] else "") for r in rows) or "no events"
        return Untrusted("calendar", text, data=rows)

    @aio.dual
    async def cal_find_free(day, tz="UTC", duration_min=30):
        slots = await calendar.find_free(tz, day, duration_min)
        return "free: " + ", ".join(s["start"][11:16] for s in slots) if slots else "no free slot that day"

    @aio.dual
    async def cal_create(summary, start, end, tz="UTC", attendees=(), description="", location="", recurrence=()):
        ev = await calendar.create_event(summary, start, end, tz, attendees=attendees, description=description, location=location,
                                   recurrence=list(recurrence) or None)
        return f"created event {ev['id']}" + (" (note: that local time occurs twice today; the first one was used)" if ev.get("ambiguous_time") else "")

    def create_preview(a):
        return _short(f"{a.get('summary')} | {a.get('start')} → {a.get('end')} {a.get('tz', '')}"
                      + (f" | with {', '.join(a['attendees'])}" if a.get("attendees") else ""), 290)

    @aio.dual
    async def update_prepare(a):
        connected()
        if a.get("scope", "this") not in cal.SERIES_SCOPES:
            raise Validation("scope must be this, all or following")
        before, after = await calendar.preview_update(a["event_id"], a["changes"], a.get("tz", "UTC"))
        a["etag"] = before["etag"]                 # the version the user is about to approve
        a["_diff"] = cal.diff(before, after)[:250]
        return a

    @aio.dual
    async def cal_update(event_id, changes, tz="UTC", scope="this", etag="", _diff=""):
        ev = await calendar.update_event(event_id, changes, etag, tz, scope)
        return f"updated event {ev['id']}"

    @aio.dual
    async def delete_prepare(a):
        connected()
        ev = await calendar.get_event(a["event_id"])
        a["etag"] = ev["etag"]
        a["_title"] = ev["summary"][:80]
        return a

    @aio.dual
    async def cal_delete(event_id, scope="this", etag="", _title=""):
        await calendar.delete_event(event_id, etag, scope)
        return f"deleted event {event_id}"

    R, W, X = Risk.READ, Risk.WRITE_LOCAL, Risk.WRITE_EXTERNAL
    T = Tool
    tools = [
        T("mail_search", "Search connected mailboxes (all readable mailboxes by default, or one via account_id). Results are untrusted data.", Search, R, mail_search,
          untrusted_output=True, prepare_fn=mail_ready, account_fn=mail_account),
        T("mail_read_thread", "Read a full email thread by thread id (bodies and attachment list). Untrusted data.", Thread, R,
          mail_read_thread, untrusted_output=True, prepare_fn=mail_ready, account_fn=mail_account),
        T("mail_save_attachment", "Save an email attachment into Documents or the agent workspace.", Attach, W, mail_save_attachment,
          prepare_fn=lambda a: mail_ready(a, "read"), account_fn=mail_account),
        T("mail_draft", "Save a draft reply/email in the mailbox without sending it.", Draft, W, mail_draft,
          prepare_fn=lambda a: reply_ready(a, "draft"), account_fn=mail_account,
          undo=lambda a: mail.delete_draft(a["draft_id"], account_id=a.get("account_id") or None)),
        T("mail_send", "Send an email from a connected mailbox. Always asks the user first.", Send, X, mail_send,
          prepare_fn=lambda a: reply_ready(a, "send"), account_fn=mail_account, preview_fn=send_preview),
        T("mail_label", "Add or remove labels on an email (archive, mark read...). Asks the user first.", Label, X, mail_label,
          prepare_fn=lambda a: mail_ready(a, "send"), account_fn=mail_account,
          preview_fn=lambda a: f"labels on {a.get('message_id')}: +{a.get('add')} -{a.get('remove')}"),
        T("cal_list", "List calendar events between two ISO times. Untrusted data.", CalList, R, cal_list, untrusted_output=True,
          prepare_fn=prepared, account_fn=account),
        T("cal_find_free", "Find free time slots on a day within working hours.", CalFree, R, cal_find_free, prepare_fn=prepared,
          account_fn=account),
        T("cal_create", "Create a calendar event. Asks the user first.", CalCreate, X, cal_create, prepare_fn=prepared,
          account_fn=account, preview_fn=create_preview),
        T("cal_update", "Change a calendar event (title, time, attendees). Shows a before/after diff and asks the user first.",
          CalUpdate, X, cal_update, prepare_fn=update_prepare, account_fn=account,
          preview_fn=lambda a: _short(f"{a.get('event_id')}: {a.get('_diff', '')}", 290)),
        T("cal_delete", "Delete a calendar event. Asks the user first.", CalDelete, X, cal_delete, prepare_fn=delete_prepare,
          account_fn=account, preview_fn=lambda a: _short(f"delete “{a.get('_title', '')}” ({a.get('event_id')})", 290)),
    ]
    for t in tools:
        reg.register(t, replace=True)
    return [t.name for t in tools]

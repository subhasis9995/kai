"""Gmail adapter (A-GO2): search, full-MIME threads, attachments, drafts, send. Header injection is rejected."""
import asyncio
import base64
import email.policy
import email.utils
import logging
import re
from email.message import EmailMessage

from ..errors import AuthRequired, NotFound, Validation
from ..tools import extract_text
from .client import GoogleClient

log = logging.getLogger("kai.google.gmail")
HEADERS = ("From", "To", "Cc", "Subject", "Date", "Message-ID", "In-Reply-To", "References", "List-Unsubscribe", "Auto-Submitted", "Precedence")
MAX_BODY = 20_000
MAX_ATTACH = 25 * 1024 * 1024


def _b64(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


def _hdr(payload: dict, name: str) -> str:
    for h in payload.get("headers", []):
        if h["name"].lower() == name.lower():
            return h["value"]
    return ""


def _walk(part: dict):
    yield part
    for p in part.get("parts", []) or []:
        yield from _walk(p)


def body_text(payload: dict) -> str:
    """Prefer text/plain; fall back to text/html converted to text. Attachments are never inlined."""
    plain, html = [], []
    for p in _walk(payload):
        if p.get("filename"):
            continue
        data = (p.get("body") or {}).get("data")
        if not data:
            continue
        mt = p.get("mimeType", "")
        if mt == "text/plain":
            plain.append(_b64(data).decode("utf-8", errors="replace"))
        elif mt == "text/html":
            html.append(_b64(data).decode("utf-8", errors="replace"))
    if plain:
        return "\n".join(plain).strip()[:MAX_BODY]
    return extract_text("\n".join(html))[:MAX_BODY] if html else ""


def _date_ts(m: dict, p: dict) -> int:
    """Epoch seconds: Gmail's own `internalDate` (ms) when present, else the Date header, else 0."""
    try:
        if m.get("internalDate"):
            return int(m["internalDate"]) // 1000
        parsed = email.utils.parsedate_to_datetime(_hdr(p, "Date"))
        return int(parsed.timestamp()) if parsed else 0
    except (TypeError, ValueError):
        return 0


def parse_message(m: dict) -> dict:
    p = m.get("payload", {})
    atts = [{"id": x["body"]["attachmentId"], "filename": x["filename"], "mime": x.get("mimeType", ""),
             "size": x["body"].get("size", 0)} for x in _walk(p) if x.get("filename") and (x.get("body") or {}).get("attachmentId")]
    return {"id": m["id"], "thread_id": m.get("threadId", ""), "from": _hdr(p, "From"), "to": _hdr(p, "To"),
            "cc": _hdr(p, "Cc"), "subject": _hdr(p, "Subject"), "date": _hdr(p, "Date"), "snippet": m.get("snippet", ""),
            "labels": m.get("labelIds", []), "message_id": _hdr(p, "Message-ID"), "references": _hdr(p, "References"),
            "in_reply_to": _hdr(p, "In-Reply-To"), "body": body_text(p), "attachments": atts,
            "list_unsubscribe": _hdr(p, "List-Unsubscribe"), "auto_submitted": _hdr(p, "Auto-Submitted"),
            "precedence": _hdr(p, "Precedence"), "date_ts": _date_ts(m, p)}


def _clean_header(v: str, name: str) -> str:
    if re.search(r"[\r\n]", v or ""):
        raise Validation(f"line breaks are not allowed in {name}")
    return (v or "").strip()


def _addrs(v, name):
    items = v if isinstance(v, (list, tuple)) else ([v] if v else [])
    out = []
    for a in items:
        a = _clean_header(a, name)
        _, addr = email.utils.parseaddr(a)
        if not re.match(r"^[^@\s,;<>]+@[^@\s,;<>]+\.[A-Za-z]{2,}$", addr):
            raise Validation(f"invalid address in {name}: {a!r}")
        out.append(a)
    return out


def build_message(to, subject, body, *, cc=(), bcc=(), sender="", in_reply_to="", references="", attachments=()) -> EmailMessage:
    """RFC 5322 message (CRLF policy). Every header is checked for line breaks and every address is validated."""
    msg = EmailMessage(policy=email.policy.SMTP)
    to_l = _addrs(to, "To")
    if not to_l:
        raise Validation("at least one recipient is required")
    msg["To"] = ", ".join(to_l)
    if cc:
        msg["Cc"] = ", ".join(_addrs(cc, "Cc"))
    if bcc:
        msg["Bcc"] = ", ".join(_addrs(bcc, "Bcc"))
    if sender:
        msg["From"] = _clean_header(sender, "From")
    msg["Subject"] = _clean_header(subject, "Subject")
    if in_reply_to:
        msg["In-Reply-To"] = _clean_header(in_reply_to, "In-Reply-To")
        msg["References"] = _clean_header((references + " " + in_reply_to).strip(), "References")
    msg.set_content(body or "")
    for a in attachments:
        data = a["data"]
        if len(data) > MAX_ATTACH:
            raise Validation("attachment is too large (max 25 MB)")
        mt, _, st = (a.get("mime") or "application/octet-stream").partition("/")
        msg.add_attachment(data, maintype=mt, subtype=st or "octet-stream", filename=_clean_header(a["filename"], "attachment name"))
    return msg


def build_raw(to, subject, body, **kw) -> str:
    """base64url of the RFC 5322 message, as the Gmail API expects."""
    return base64.urlsafe_b64encode(build_message(to, subject, body, **kw).as_bytes()).decode()


class GmailProvider:
    name = "gmail"

    def __init__(self, auth, sleep=None, email=None):
        self.auth = auth
        self.email = email
        self.c = GoogleClient(auth, sleep=sleep, email=email) if sleep is not None else GoogleClient(auth, email=email)
        self.base = auth.ep.gmail

    def _need(self, scope):
        if not self.auth.has_scope(scope, email=self.email):
            raise AuthRequired("Gmail permission is missing", f"Turn on '{scope}' in Settings > Connectors > Google")

    def account_id(self):
        return f"google:{self.email}" if self.email else self.auth.account_id()

    async def search(self, query: str, limit: int = 10) -> list[dict]:
        self._need("mail.read")
        lst = await self.c.request("GET", f"{self.base}/users/me/messages", params={"q": query, "maxResults": max(1, min(limit, 25))})
        messages_refs = lst.get("messages", []) or []
        if not messages_refs:
            return []

        async def _fetch(ref):
            m = await self.c.request(
                "GET",
                f"{self.base}/users/me/messages/{ref['id']}",
                params={"format": "metadata", "metadataHeaders": list(HEADERS)},
            )
            d = parse_message(m)
            d.pop("body", None)
            return d

        return list(await asyncio.gather(*[_fetch(ref) for ref in messages_refs]))

    # ---- incremental sync primitives (PMS-02)
    async def profile(self) -> dict:
        self._need("mail.read")
        p = await self.c.request("GET", f"{self.base}/users/me/profile")
        return {"email": p.get("emailAddress", ""), "history_id": str(p.get("historyId", ""))}

    async def list_ids(self, query: str, page_token: str = "", limit: int = 500) -> tuple[list[str], str]:
        """One page of message ids (newest first) and the next page token ('' at the end). Spam and trash are excluded by Gmail."""
        self._need("mail.read")
        params = {"q": query, "maxResults": max(1, min(limit, 500))}
        if page_token:
            params["pageToken"] = page_token
        r = await self.c.request("GET", f"{self.base}/users/me/messages", params=params)
        return [m["id"] for m in r.get("messages", []) or []], r.get("nextPageToken", "") or ""

    async def get_meta(self, ids: list[str], concurrency: int = 10) -> list[dict]:
        """Headers, labels, snippet and date for each id (about `concurrency` at a time); a message deleted meanwhile is skipped."""
        self._need("mail.read")
        gate = asyncio.Semaphore(concurrency)

        async def one(mid):
            async with gate:
                try:
                    m = await self.c.request("GET", f"{self.base}/users/me/messages/{mid}",
                                             params={"format": "metadata", "metadataHeaders": list(HEADERS)})
                except NotFound:
                    return None
            d = parse_message(m)
            d.pop("body", None)
            return d

        return [d for d in await asyncio.gather(*[one(i) for i in ids]) if d]

    async def history(self, start_history_id: str, page_token: str = "") -> dict:
        """Changes since `start_history_id` as {added, deleted, changed (label edits), next, history_id}. NotFound = cursor too old."""
        self._need("mail.read")
        params = {"startHistoryId": start_history_id, "maxResults": 500,
                  "historyTypes": ["messageAdded", "messageDeleted", "labelAdded", "labelRemoved"]}
        if page_token:
            params["pageToken"] = page_token
        r = await self.c.request("GET", f"{self.base}/users/me/history", params=params)
        added, deleted, changed = [], [], []
        for h in r.get("history", []) or []:
            added += [x["message"]["id"] for x in h.get("messagesAdded", [])]
            deleted += [x["message"]["id"] for x in h.get("messagesDeleted", [])]
            changed += [x["message"]["id"] for k in ("labelsAdded", "labelsRemoved") for x in h.get(k, [])]
        return {"added": added, "deleted": deleted, "changed": changed, "next": r.get("nextPageToken", "") or "",
                "history_id": str(r.get("historyId", ""))}

    async def get_thread(self, thread_id: str) -> list[dict]:
        self._need("mail.read")
        t = await self.c.request("GET", f"{self.base}/users/me/threads/{thread_id}", params={"format": "full"})
        return [parse_message(m) for m in t.get("messages", [])]

    async def attachment(self, message_id: str, attachment_id: str) -> bytes:
        self._need("mail.read")
        a = await self.c.request("GET", f"{self.base}/users/me/messages/{message_id}/attachments/{attachment_id}")
        data = _b64(a.get("data", ""))
        if len(data) > MAX_ATTACH:
            raise Validation("attachment is too large")
        return data

    async def create_draft(self, to, subject, body, *, cc=(), bcc=(), thread_id="", in_reply_to="", references="", attachments=()) -> dict:
        self._need("mail.compose")
        raw = build_raw(to, subject, body, cc=cc, bcc=bcc, in_reply_to=in_reply_to, references=references, attachments=attachments)
        msg = {"raw": raw, **({"threadId": thread_id} if thread_id else {})}
        d = await self.c.request("POST", f"{self.base}/users/me/drafts", json={"message": msg})
        return {"draft_id": d["id"], "message_id": d.get("message", {}).get("id", "")}

    async def delete_draft(self, draft_id: str):
        self._need("mail.compose")
        await self.c.request("DELETE", f"{self.base}/users/me/drafts/{draft_id}", raw=True)

    async def send(self, to, subject, body, *, cc=(), bcc=(), thread_id="", in_reply_to="", references="", attachments=()) -> dict:
        self._need("mail.send")
        raw = build_raw(to, subject, body, cc=cc, bcc=bcc, in_reply_to=in_reply_to, references=references, attachments=attachments)
        m = await self.c.request("POST", f"{self.base}/users/me/messages/send", json={"raw": raw, **({"threadId": thread_id} if thread_id else {})})
        return {"message_id": m.get("id", ""), "thread_id": m.get("threadId", "")}

    async def modify_labels(self, message_id: str, add=(), remove=()) -> dict:
        self._need("mail.modify")
        return await self.c.request("POST", f"{self.base}/users/me/messages/{message_id}/modify",
                              json={"addLabelIds": list(add), "removeLabelIds": list(remove)})

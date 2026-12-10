"""Generic mail (A-GO4): IMAP for reading and drafts, SMTP for sending, with an app password kept in the vault.
Same interface as the Gmail provider, so the agent tools and reviews work unchanged. Works with any provider
(Outlook, Yahoo, iCloud, Fastmail, Gmail with an app password) without a Google Cloud project."""
import asyncio
import datetime
import email
import email.policy
import email.utils
import imaplib
import logging
import re
import smtplib
import ssl
import time

from .. import aio
from ..errors import AuthRequired, NotFound, ProviderDown, Validation
from ..llm import aw
from ..tools import extract_text
from .gmail import MAX_ATTACH, MAX_BODY, GmailProvider, build_message
from .prefs import can_access as _can_access
from .prefs import migrate_mail_keys, normalize_prefs, validate_prefs_patch

log = logging.getLogger("kai.google.imap")
FLAGS = {"UNREAD": ("-", r"\Seen"), "STARRED": ("+", r"\Flagged"), "READ": ("+", r"\Seen"), "TRASH": ("+", r"\Deleted")}


_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
_INTERNAL_RE = re.compile(r'INTERNALDATE "\s*(\d{1,2})-([A-Za-z]{3})-(\d{4}) (\d\d):(\d\d):(\d\d) ([+-])(\d\d)(\d\d)"')


def _internal_ts(meta: str) -> int:
    """Epoch seconds from an IMAP INTERNALDATE field (month names are English by spec, so no locale is involved)."""
    m = _INTERNAL_RE.search(meta)
    if not m or m.group(2).title() not in _MONTHS:
        return 0
    d, mon, y, hh, mm, ss, sign, oh, om = m.groups()
    off = datetime.timedelta(hours=int(oh), minutes=int(om)) * (1 if sign == "+" else -1)
    tz = datetime.timezone(off)
    return int(datetime.datetime(int(y), _MONTHS.index(mon.title()) + 1, int(d), int(hh), int(mm), int(ss), tzinfo=tz).timestamp())


def _header_ts(date_header: str) -> int:
    try:
        p = email.utils.parsedate_to_datetime(date_header)
        return int(p.timestamp()) if p else 0
    except (TypeError, ValueError):
        return 0


def _decode_body(msg) -> str:
    part = msg.get_body(preferencelist=("plain",))
    if part is not None:
        return part.get_content().strip()[:MAX_BODY]
    part = msg.get_body(preferencelist=("html",))
    return extract_text(part.get_content())[:MAX_BODY] if part is not None else ""


def parse_rfc822(uid: str, raw: bytes, thread_id: str = "") -> dict:
    m = email.message_from_bytes(raw, policy=email.policy.default)
    atts = []
    for i, p in enumerate(m.iter_attachments()):
        atts.append({"id": str(i), "filename": p.get_filename() or f"attachment-{i}", "mime": p.get_content_type(),
                     "size": len(p.get_payload(decode=True) or b"")})
    body = _decode_body(m)
    return {"id": uid, "thread_id": thread_id or uid, "from": str(m["From"] or ""), "to": str(m["To"] or ""), "cc": str(m["Cc"] or ""),
            "subject": str(m["Subject"] or ""), "date": str(m["Date"] or ""), "snippet": re.sub(r"\s+", " ", body)[:120],
            "labels": [], "message_id": str(m["Message-ID"] or ""), "references": str(m["References"] or ""),
            "in_reply_to": str(m["In-Reply-To"] or ""), "body": body, "attachments": atts,
            "list_unsubscribe": str(m["List-Unsubscribe"] or ""), "auto_submitted": str(m["Auto-Submitted"] or ""),
            "precedence": str(m["Precedence"] or "")}


class ImapSmtpProvider:
    name = "imap"

    def __init__(self, cfg: dict, vault, imap_factory=None, smtp_factory=None, sleep=asyncio.sleep):
        """cfg: imap_host, imap_port(993), smtp_host, smtp_port(465|587), user, password_handle, from_name."""
        self.cfg, self.vault, self.sleep = cfg, vault, sleep
        self._pw: str | None = None   # app password, fetched on the loop before a blocking op runs on the pool
        self._imap_factory = imap_factory or self._real_imap
        self._smtp_factory = smtp_factory or self._real_smtp

    def account_id(self) -> str:
        return f"imap:{self.cfg['user']}" if self.cfg.get("user") and self.vault.has(self.cfg.get("password_handle", "")) else ""

    # ---- connections
    def _real_imap(self):
        return imaplib.IMAP4_SSL(self.cfg["imap_host"], int(self.cfg.get("imap_port", 993)), ssl_context=ssl.create_default_context(),
                                 timeout=20)

    def _real_smtp(self):
        port = int(self.cfg.get("smtp_port", 465))
        if port == 465:
            return smtplib.SMTP_SSL(self.cfg["smtp_host"], port, context=ssl.create_default_context(), timeout=20)
        s = smtplib.SMTP(self.cfg["smtp_host"], port, timeout=20)
        s.starttls(context=ssl.create_default_context())
        return s

    async def _prime(self) -> None:
        """Reveal the app password on the loop (vault access is async + audited) for the sync helpers on the pool."""
        self._pw = await aw(self.vault.reveal(self.cfg["password_handle"]))

    def _password(self) -> str:
        if self._pw is not None:
            return self._pw
        return self.vault.reveal(self.cfg["password_handle"])   # direct sync use (tests / worker thread)

    def _imap(self):
        try:
            c = self._imap_factory()
            c.login(self.cfg["user"], self._password())
            return c
        except imaplib.IMAP4.error as e:
            raise AuthRequired("The mail server rejected the sign-in", "Check the address and app password") from e
        except (OSError, ssl.SSLError) as e:
            raise ProviderDown("Could not reach the mail server", str(e)[:100]) from e

    @staticmethod
    def _search_terms(q: str) -> list[str]:
        q = (q or "").strip()
        if q in ("", "in:inbox", "ALL"):
            return ["ALL"]
        if q == "is:unread":
            return ["UNSEEN"]
        m = re.match(r"^from:(\S+)$", q)
        if m:
            return ["FROM", m.group(1)]
        return ["TEXT", q.replace('"', "")]

    # ---- read
    def _search_sync(self, query: str, limit: int = 10) -> list[dict]:
        c = self._imap()
        try:
            c.select("INBOX", readonly=True)
            typ, data = c.uid("SEARCH", None, *self._search_terms(query))
            uids = (data[0] or b"").split()[-max(1, min(limit, 25)):][::-1]
            out = []
            for u in uids:
                typ, d = c.uid("FETCH", u, "(BODY.PEEK[HEADER])")
                if typ == "OK" and d and d[0]:
                    m = parse_rfc822(u.decode(), d[0][1] + b"\r\n")
                    m.pop("body", None)
                    out.append(m)
            return out
        finally:
            self._close(c)

    def _get_thread_sync(self, thread_id: str) -> list[dict]:
        c = self._imap()
        try:
            c.select("INBOX", readonly=True)
            typ, d = c.uid("FETCH", thread_id, "(BODY.PEEK[])")
            if typ != "OK" or not d or not d[0]:
                raise NotFound("that message was not found")
            root = parse_rfc822(thread_id, d[0][1], thread_id)
            msgs = [root]
            mid = root["message_id"]
            if mid:
                seen = {thread_id}
                for hdr in ("References", "In-Reply-To"):
                    typ, found = c.uid("SEARCH", None, "HEADER", hdr, mid)
                    for u in (found[0] or b"").split():
                        if u.decode() in seen:
                            continue
                        seen.add(u.decode())
                        t, dd = c.uid("FETCH", u, "(BODY.PEEK[])")
                        if t == "OK" and dd and dd[0]:
                            msgs.append(parse_rfc822(u.decode(), dd[0][1], thread_id))
            return msgs
        finally:
            self._close(c)

    def _attachment_sync(self, message_id: str, attachment_id: str) -> bytes:
        c = self._imap()
        try:
            c.select("INBOX", readonly=True)
            typ, d = c.uid("FETCH", message_id, "(BODY.PEEK[])")
            if typ != "OK" or not d or not d[0]:
                raise NotFound("that message was not found")
            m = email.message_from_bytes(d[0][1], policy=email.policy.default)
            parts = list(m.iter_attachments())
            if not attachment_id.isdigit() or int(attachment_id) >= len(parts):
                raise NotFound("that attachment was not found")
            data = parts[int(attachment_id)].get_payload(decode=True) or b""
            if len(data) > MAX_ATTACH:
                raise Validation("attachment is too large")
            return data
        finally:
            self._close(c)

    # ---- write
    def _msg(self, to, subject, body, **kw):
        sender = self.cfg.get("from_name", "")
        return self._with_id(build_message(to, subject, body, sender=f"{sender} <{self.cfg['user']}>" if sender else self.cfg["user"], **kw))

    def _with_id(self, msg):
        msg["Message-ID"] = email.utils.make_msgid(domain=self.cfg["user"].split("@")[-1])
        return msg

    def _create_draft_sync(self, to, subject, body, *, cc=(), bcc=(), thread_id="", in_reply_to="", references="", attachments=()) -> dict:
        msg = self._msg(to, subject, body, cc=cc, bcc=bcc, in_reply_to=in_reply_to, references=references, attachments=attachments)
        folder = self.cfg.get("drafts_folder", "Drafts")
        c = self._imap()
        try:
            typ, d = c.append(folder, r"(\Draft)", imaplib.Time2Internaldate(time.time()), msg.as_bytes())
            if typ != "OK":
                raise ProviderDown("The mail server refused to save the draft")
            m = re.search(r"APPENDUID\s+\d+\s+(\d+)", " ".join(x.decode() if isinstance(x, bytes) else str(x) for x in (d or [])))
            uid = m.group(1) if m else ""
            if not uid:  # server without UIDPLUS: find the draft we just saved by its Message-ID
                c.select(folder)
                typ, found = c.uid("SEARCH", None, "HEADER", "Message-ID", str(msg["Message-ID"]))
                ids = (found[0] or b"").split() if typ == "OK" and found else []
                uid = ids[-1].decode() if ids else ""
            return {"draft_id": uid or "unknown", "message_id": str(msg["Message-ID"])}
        finally:
            self._close(c)

    def _delete_draft_sync(self, draft_id: str):
        c = self._imap()
        try:
            c.select(self.cfg.get("drafts_folder", "Drafts"))
            c.uid("STORE", draft_id, "+FLAGS", r"(\Deleted)")
            c.expunge()
        finally:
            self._close(c)

    def _send_sync(self, to, subject, body, *, cc=(), bcc=(), thread_id="", in_reply_to="", references="", attachments=()) -> dict:
        msg = self._msg(to, subject, body, cc=cc, bcc=bcc, in_reply_to=in_reply_to, references=references, attachments=attachments)
        recipients = [a for h in ("To", "Cc", "Bcc") for a in (msg[h].addresses if msg[h] else [])]
        rcpt = [x.addr_spec for x in recipients]
        try:
            s = self._smtp_factory()
            try:
                s.login(self.cfg["user"], self._password())
                refused = s.sendmail(self.cfg["user"], rcpt, msg.as_bytes())
            finally:
                try:
                    s.quit()
                except (smtplib.SMTPException, OSError):
                    pass
        except smtplib.SMTPAuthenticationError as e:
            raise AuthRequired("The mail server rejected the sign-in", "Check the address and app password") from e
        except (smtplib.SMTPException, OSError) as e:
            raise ProviderDown("Could not send through the mail server", str(e)[:100]) from e
        if refused:
            raise ProviderDown("The server refused some recipients", ", ".join(refused)[:100])
        return {"message_id": str(msg["Message-ID"] or ""), "thread_id": thread_id}

    def _modify_labels_sync(self, message_id: str, add=(), remove=()) -> dict:
        c = self._imap()
        try:
            c.select("INBOX")
            for name, sign_default in [(n, "+") for n in add] + [(n, "-") for n in remove]:
                if name.upper() not in FLAGS:
                    raise Validation(f"label {name!r} is not supported", f"Use one of {sorted(FLAGS)}")
                sign, flag = FLAGS[name.upper()]
                if sign_default == "-":
                    sign = "-" if sign == "+" else "+"
                c.uid("STORE", message_id, f"{sign}FLAGS", f"({flag})")
            return {"id": message_id}
        finally:
            self._close(c)

    # ---- async surface: imaplib/smtplib are blocking libraries, so every operation runs on the blocking pool
    # (sockets carry a 20 s timeout; cancelling the awaiting task abandons the worker, which ends by that timeout)
    async def search(self, query: str, limit: int = 10) -> list[dict]:
        await self._prime()
        return await aio.run_blocking(self._search_sync, query, limit)

    async def get_thread(self, thread_id: str) -> list[dict]:
        await self._prime()
        return await aio.run_blocking(self._get_thread_sync, thread_id)

    async def attachment(self, message_id: str, attachment_id: str) -> bytes:
        await self._prime()
        return await aio.run_blocking(self._attachment_sync, message_id, attachment_id)

    async def create_draft(self, to, subject, body, **kw) -> dict:
        await self._prime()
        return await aio.run_blocking(lambda: self._create_draft_sync(to, subject, body, **kw))

    async def delete_draft(self, draft_id: str):
        await self._prime()
        return await aio.run_blocking(self._delete_draft_sync, draft_id)

    async def send(self, to, subject, body, **kw) -> dict:
        await self._prime()
        return await aio.run_blocking(lambda: self._send_sync(to, subject, body, **kw))

    async def modify_labels(self, message_id: str, add=(), remove=()) -> dict:
        await self._prime()
        return await aio.run_blocking(self._modify_labels_sync, message_id, add, remove)

    # ---- incremental sync primitives (PMS-03)
    @staticmethod
    def _imap_labels(flags: str) -> list[str]:
        f = set(flags.split())
        labels = ["INBOX"]
        if "\\Seen" not in f:
            labels.append("UNREAD")
        if "\\Flagged" in f:
            labels.append("STARRED")
        if "\\Deleted" in f:
            labels.append("TRASH")
        return labels

    @staticmethod
    def _imap_date(ts: int) -> str:
        d = datetime.datetime.fromtimestamp(ts, datetime.UTC)
        return f"{d.day:02d}-{_MONTHS[d.month - 1]}-{d.year}"

    @staticmethod
    def _entries(data):
        """(meta line, literal bytes or None) for each FETCH answer, whatever shape imaplib returned it in."""
        for it in data or []:
            if isinstance(it, tuple):
                yield it[0].decode("latin-1"), it[1]
            elif isinstance(it, bytes) and it.strip() not in (b")", b""):
                yield it.decode("latin-1"), None

    def _list_uids_sync(self, since_ts: int | None, after_uid: int | None, before_uid: int | None = None) -> dict:
        c = self._imap()
        try:
            c.select("INBOX", readonly=True)
            info = {}
            for name in ("UIDVALIDITY", "UIDNEXT"):
                _, d = c.response(name)
                info[name] = (d[0].decode() if d and d[0] else "")
            if before_uid is not None:
                typ, data = c.uid("SEARCH", None, "UID", f"1:{max(before_uid - 1, 1)}")
            elif after_uid is not None:
                typ, data = c.uid("SEARCH", None, "UID", f"{after_uid + 1}:*")
            else:
                typ, data = c.uid("SEARCH", None, "SINCE", self._imap_date(int(since_ts or 0)))
            uids = sorted(int(x) for x in (data[0] or b"").split()) if typ == "OK" else []
            return {"uidvalidity": info["UIDVALIDITY"], "uidnext": int(info["UIDNEXT"] or 0), "uids": uids}
        finally:
            self._close(c)

    def _fetch_headers_sync(self, uids: list[int]) -> list[dict]:
        c = self._imap()
        try:
            c.select("INBOX", readonly=True)
            typ, data = c.uid("FETCH", ",".join(str(u) for u in uids), "(UID FLAGS INTERNALDATE BODY.PEEK[HEADER])")
            out = []
            for meta, raw in self._entries(data):
                u = re.search(r"UID (\d+)", meta)
                if raw is None or not u:
                    continue
                m = parse_rfc822(u.group(1), raw + b"\r\n")
                m.pop("body", None)
                fl = re.search(r"FLAGS \(([^)]*)\)", meta)
                m["labels"] = self._imap_labels(fl.group(1) if fl else "")
                m["date_ts"] = _internal_ts(meta) or _header_ts(m["date"])
                out.append(m)
            return out
        finally:
            self._close(c)

    def _flags_sync(self, lo: int, hi: int) -> dict[int, list[str]]:
        c = self._imap()
        try:
            c.select("INBOX", readonly=True)
            _, data = c.uid("FETCH", f"{lo}:{hi}", "(UID FLAGS)")
            out = {}
            for meta, _raw in self._entries(data):
                m = re.search(r"UID (\d+) FLAGS \(([^)]*)\)", meta)
                if m:
                    out[int(m.group(1))] = self._imap_labels(m.group(2))
            return out
        finally:
            self._close(c)

    async def _sync_call(self, fn, *a):
        await self._prime()
        try:
            return await aio.run_blocking(fn, *a)
        except (imaplib.IMAP4.error, OSError) as e:
            raise ProviderDown("Could not read the mailbox", str(e)[:100]) from e

    async def list_uids(self, since_ts: int | None = None, after_uid: int | None = None, before_uid: int | None = None) -> dict:
        """{uidvalidity, uidnext, uids}: INBOX uids on/after a day, strictly after `after_uid`, or strictly below `before_uid`."""
        return await self._sync_call(self._list_uids_sync, since_ts, after_uid, before_uid)

    async def fetch_headers(self, uids: list[int]) -> list[dict]:
        return await self._sync_call(self._fetch_headers_sync, list(uids))

    async def flags_for(self, lo: int, hi: int) -> dict[int, list[str]]:
        """uid -> labels for every message still in INBOX between two uids (a uid missing from the answer is gone)."""
        return await self._sync_call(self._flags_sync, lo, hi)

    @staticmethod
    def _close(c):
        try:
            c.close()
        except (imaplib.IMAP4.error, OSError):
            pass
        try:
            c.logout()
        except (imaplib.IMAP4.error, OSError):
            pass


class MailRouter:
    """Delegates to the mail provider the user chose (Settings) or selected account. Tools talk to this."""

    def __init__(self, store, gmail, imap_factory, vault=None):
        self.st, self.gmail, self._imap_factory, self.vault = store, gmail, imap_factory, vault

    def list_accounts(self) -> list[dict]:
        out = []
        active = self.active_account_id()
        all_prefs = self.all_account_prefs()
        # 1. Google accounts
        if hasattr(self.gmail, "auth") and hasattr(self.gmail.auth, "accounts"):
            for ga in self.gmail.auth.accounts():
                aid = f"google:{ga['email']}"
                prefs = normalize_prefs(all_prefs.get(aid))
                out.append({
                    "id": aid,
                    "type": "gmail",
                    "email": ga["email"],
                    "name": ga["email"],
                    "provider": "gmail",
                    "status": ga["status"],
                    "is_active": (aid == active),
                    **prefs,
                })
        # 2. IMAP accounts
        accounts_list = self.st.get_setting("mail.imap_accounts", []) or []
        legacy_imap = self.st.get_setting("mail.imap", {}) or {}
        if legacy_imap.get("user") and not any(a.get("user") == legacy_imap.get("user") for a in accounts_list):
            accounts_list = [legacy_imap, *accounts_list]
        for im in accounts_list:
            if not im.get("user"):
                continue
            aid = im.get("id") or f"imap:{im['user']}"
            prefs = normalize_prefs(all_prefs.get(aid))
            out.append({
                "id": aid,
                "type": "imap",
                "email": im["user"],
                "name": im.get("from_name") or im.get("provider_preset") or im["user"],
                "provider": "imap",
                "status": "connected",
                "is_active": (aid == active),
                "imap_host": im.get("imap_host", ""),
                "smtp_host": im.get("smtp_host", ""),
                **prefs,
            })
        return out

    def all_account_prefs(self) -> dict[str, dict]:
        raw = self.st.get_setting("mail.account_prefs", {}) or {}
        return dict(raw) if isinstance(raw, dict) else {}

    def get_account_prefs(self, account_id: str) -> dict:
        return normalize_prefs(self.all_account_prefs().get(account_id))

    def set_account_prefs(self, account_id: str, patch: dict) -> dict:
        clean = validate_prefs_patch(patch)
        all_prefs = self.all_account_prefs()
        if clean.get("is_default_sender"):
            for k, v in list(all_prefs.items()):
                if k != account_id and isinstance(v, dict) and v.get("is_default_sender"):
                    all_prefs[k] = {**v, "is_default_sender": False}
        merged = normalize_prefs({**all_prefs.get(account_id, {}), **clean})
        all_prefs[account_id] = merged
        self.st.set_setting("mail.account_prefs", all_prefs)
        return merged

    def default_sender_id(self) -> str:
        for aid, p in self.all_account_prefs().items():
            if isinstance(p, dict) and p.get("is_default_sender"):
                return aid
        return self.active_account_id()

    def can_access(self, account_id: str, level: str) -> bool:
        return _can_access(self.get_account_prefs(account_id), level)

    def migrate_keys(self) -> dict:
        return migrate_mail_keys(self.st, self.active_account_id())

    def active_account_id(self) -> str:
        saved = self.st.get_setting("mail.active_account", "")
        if saved:
            return saved
        kind = self.st.get_setting("mail.provider", "gmail")
        if kind == "imap":
            cfg = self.st.get_setting("mail.imap", {}) or {}
            if cfg.get("user"):
                return f"imap:{cfg['user']}"
        elif hasattr(self.gmail, "auth"):
            a = self.gmail.auth.account()
            if a:
                return f"google:{a['email']}"
        return ""

    def set_active_account(self, account_id: str):
        self.st.set_setting("mail.active_account", account_id)
        if account_id.startswith("google:"):
            email = account_id.split("google:", 1)[1]
            if hasattr(self.gmail, "auth") and hasattr(self.gmail.auth, "set_active_email"):
                self.gmail.auth.set_active_email(email)
            self.st.set_setting("mail.provider", "gmail")
        elif account_id.startswith("imap:"):
            self.st.set_setting("mail.provider", "imap")

    def resolve_provider(self, account_id: str | None = None):
        if not account_id or account_id == self.active_account_id():
            return self.provider()
        if account_id.startswith("google:"):
            email = account_id.split("google:", 1)[1]
            return GmailProvider(self.gmail.auth, email=email)
        if account_id.startswith("imap:"):
            return self._imap_for(account_id)
        return self.provider()

    def _imap_for(self, account_id: str):
        """The IMAP provider for exactly this account. The legacy `mail.imap` dict holds only the
        last-added account, so it is used only when it is this one (or nothing else matches)."""
        user = account_id.split("imap:", 1)[1] if account_id.startswith("imap:") else ""
        legacy = self.st.get_setting("mail.imap", {}) or {}
        if user and legacy.get("user") == user:
            return self._imap_factory()
        accounts_list = self.st.get_setting("mail.imap_accounts", []) or []
        match = next((a for a in accounts_list if a.get("user") == user or a.get("id") == account_id), None)
        if match:
            v = self.vault or getattr(self.gmail.auth, "vault", None)
            return ImapSmtpProvider(match, v)
        return self._imap_factory()

    def provider(self):
        active = self.active_account_id()
        if active.startswith("imap:"):
            return self._imap_for(active)
        if self.st.get_setting("mail.provider", "gmail") == "imap":
            return self._imap_factory()
        if active.startswith("google:") and hasattr(self.gmail, "auth"):
            email = active.split("google:", 1)[1]
            return GmailProvider(self.gmail.auth, email=email)
        return self.gmail

    def kind(self) -> str:
        active = self.active_account_id()
        if active.startswith("imap:"):
            return "imap"
        if active.startswith("google:"):
            return "gmail"
        return self.st.get_setting("mail.provider", "gmail")

    def account_id(self):
        return self.provider().account_id()

    # Every operation is async (`await mail.search(...)`); @aio.dual keeps not-yet-migrated sync callers
    # (pdf jobs, activity probes) working until the migration finishes.
    @aio.dual
    async def search(self, query: str, limit: int = 10, account_id: str | None = None) -> list[dict]:
        return await self.resolve_provider(account_id).search(query, limit)

    @aio.dual
    async def get_thread(self, thread_id: str, account_id: str | None = None) -> list[dict]:
        return await self.resolve_provider(account_id).get_thread(thread_id)

    @aio.dual
    async def attachment(self, message_id: str, attachment_id: str, account_id: str | None = None) -> bytes:
        return await self.resolve_provider(account_id).attachment(message_id, attachment_id)

    @aio.dual
    async def create_draft(self, *a, account_id: str | None = None, **kw) -> dict:
        return await self.resolve_provider(account_id).create_draft(*a, **kw)

    @aio.dual
    async def delete_draft(self, draft_id: str, account_id: str | None = None):
        return await self.resolve_provider(account_id).delete_draft(draft_id)

    @aio.dual
    async def send(self, *a, account_id: str | None = None, **kw) -> dict:
        return await self.resolve_provider(account_id).send(*a, **kw)

    @aio.dual
    async def modify_labels(self, *a, account_id: str | None = None, **kw) -> dict:
        return await self.resolve_provider(account_id).modify_labels(*a, **kw)

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        return getattr(self.provider(), name)

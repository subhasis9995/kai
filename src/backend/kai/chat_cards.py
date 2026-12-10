"""Chat commands that answer with inline cards (A-CH3): /mail and /agenda.

Each command runs the SAME registry tool the agent would use, through the Executor (policy, audit, taint), then turns the
structured result into cards. Card payloads are plain data; the UI renders them and never runs anything from them."""
import datetime
import inspect
import logging
import re
from dataclasses import dataclass, field

from . import aio
from .policy import Ctx
from .xcall import xcall

log = logging.getLogger("kai.chat_cards")
COMMANDS = ("mail", "agenda")
USAGE = {
    "mail": "/mail [search]  e.g. /mail from:boss",
    "agenda": "/agenda  shows today and tomorrow",
}


@dataclass
class TurnContext:
    """What a card command may know about the conversation (PI-11): a bounded history recap, recalled facts, the profile,
    and the previous card command's results so "the second one" can be resolved. All data, never instructions."""
    history: str = ""
    recalled: str = ""
    profile: dict = field(default_factory=dict)
    last_cards: list = field(default_factory=list)   # [{"from":..., "subject":...}] of the previous /mail, in order


_ORDINALS = {"first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3, "fourth": 4, "4th": 4, "fifth": 5, "5th": 5}


def ordinal_of(arg: str) -> int | None:
    m = re.fullmatch(r"(?:open |show |read )?(?:the )?(first|second|third|fourth|fifth|\d(?:st|nd|rd|th)) one", (arg or "").strip().lower())
    return _ORDINALS.get(m.group(1)) if m else None


class CardCommands:
    def __init__(self, hands, automation=None, documents=None, finance=None, mail=None):
        self.h, self.auto, self.docs, self.fin, self.mail = hands, automation, documents, finance, mail

    def match(self, text: str):
        t = text.strip()
        if not t.startswith("/"):
            return None
        cmd, _, arg = t[1:].partition(" ")
        return (cmd.lower(), arg.strip()) if cmd.lower() in COMMANDS else None

    @aio.dual
    async def run(self, cmd: str, arg: str = "", ctx: TurnContext | None = None) -> tuple[str, list[dict]]:
        try:
            fn = getattr(self, f"_{cmd}")
            res = fn(arg, ctx) if ctx is not None and "ctx" in inspect.signature(fn).parameters else fn(arg)
            if inspect.isawaitable(res):
                res = await res
            return res
        except Exception as e:  # noqa: BLE001 - always answer in chat with a readable line, never a stack trace
            log.warning("chat command /%s failed: %s", cmd, type(e).__name__, exc_info=True)
            return f"I could not run /{cmd}: {getattr(e, 'message', None) or 'something went wrong'}. {getattr(e, 'hint', '') or ''}".strip(), []

    async def _call(self, tool, args):
        res = await xcall(self.h.executor.execute, tool, args, Ctx(user_text="chat command"))
        if res.status != "ok":
            raise _Fail(res.reason or res.status, "")
        return res.value

    def _parse_mailbox_hint(self, arg: str) -> tuple[str, str]:
        if not arg or self.mail is None or not hasattr(self.mail, "list_accounts"):
            return "", arg
        accts = self.mail.list_accounts()
        if not accts:
            return "", arg

        def _match_tok(tok: str) -> str:
            t = tok.strip().lower()
            if not t:
                return ""
            for a in accts:
                lbl = str(a.get("label") or "").strip().lower()
                email = str(a.get("email") or "").strip().lower()
                name = str(a.get("name") or "").strip().lower()
                if t in (lbl, email, name) or (email and email.split("@", 1)[0] == t):
                    return a["id"]
            return ""

        m = re.match(r"^@?([A-Za-z0-9._-]+):\s*(.*)$", arg.strip())
        if m:
            aid = _match_tok(m.group(1))
            if aid:
                return aid, m.group(2).strip()
        m2 = re.match(r"^@([A-Za-z0-9._-]+)(?:\s+(.*))?$", arg.strip())
        if m2:
            aid = _match_tok(m2.group(1))
            if aid:
                return aid, (m2.group(2) or "").strip()
        m3 = re.search(r"\b(?:in|from)\s+(?:my\s+)?([A-Za-z0-9._-]+)\s+(?:mail|mailbox|inbox)\b", arg, re.I)
        if m3:
            aid = _match_tok(m3.group(1))
            if aid:
                cleaned = (arg[:m3.start()] + " " + arg[m3.end():]).strip()
                return aid, cleaned
        return "", arg

    # ---- commands
    async def _mail(self, arg, ctx=None):
        account_id = ""
        n = ordinal_of(arg)
        if n and ctx is not None and 0 < n <= len(ctx.last_cards):   # "the second one" of the previous list
            prev = ctx.last_cards[n - 1]
            account_id = prev.get("account") or ""
            arg = f'from:{prev["from"]} subject:"{prev["subject"]}"'
        else:
            account_id, arg = self._parse_mailbox_hint(arg)
        args = {"query": arg or "is:unread", "limit": 8}
        if account_id:
            args["account_id"] = account_id
        v = await self._call("mail_search", args)
        rows = v.data or []
        cards = [{"type": "mail", "id": m["id"], "thread_id": m["thread_id"], "from": m["from"], "subject": m["subject"],
                  "snippet": m["snippet"], "date": m["date"], "account": m.get("account", ""),
                  "account_label": m.get("account_label", ""),
                  "attachments": [a["filename"] for a in m.get("attachments", [])]} for m in rows]
        return (f"{len(cards)} message(s) for “{arg or 'unread'}”." if cards else "No matching messages."), cards

    async def _agenda(self, arg):
        now = datetime.datetime.now(datetime.UTC)
        v = await self._call("cal_list", {"start": now.isoformat(), "end": (now + datetime.timedelta(days=2)).isoformat()})
        cards = [{"type": "calendar", "id": e["id"], "summary": e["summary"], "location": e["location"],
                  "start": e["start"].get("dateTime") or e["start"].get("date", ""), "end": e["end"].get("dateTime") or e["end"].get("date", ""),
                  "attendees": e["attendees"]} for e in (v.data or [])]
        return (f"{len(cards)} event(s) in the next two days." if cards else "Nothing on your calendar for the next two days."), cards


class _Fail(Exception):
    def __init__(self, message, hint):
        super().__init__(message)
        self.message, self.hint = message, hint

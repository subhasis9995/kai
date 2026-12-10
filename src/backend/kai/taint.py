"""Taint tracking (A-T3, CaMeL-lite). Web/mail/PDF/MCP/file content is Untrusted.

A run that has seen untrusted content is `tainted`; policy then forces review for external writes.
Provenance shows the review card whether a sensitive parameter came from the user or only from untrusted text."""
import re
from urllib.parse import urlparse

from .approvals import scan_injection
from .errors import Validation
from .tools_registry import Untrusted

EMAIL = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
SENSITIVE_KEYS = ("to", "cc", "bcc", "recipient", "recipients", "url", "path", "attendees", "email")


class TaintTracker:
    def __init__(self):
        self.tainted = False
        self.sources: list[str] = []
        self.texts: list[str] = []
        self.injection_seen = False

    def mark(self, item) -> Untrusted:
        u = item if isinstance(item, Untrusted) else Untrusted("unknown", str(item))
        self.tainted = True
        if u.source not in self.sources:
            self.sources.append(u.source)
        self.texts.append(u.text)
        if scan_injection(u.text):
            self.injection_seen = True
        return u

    def absorb(self, value):
        """Feed a tool result; only Untrusted values taint."""
        if isinstance(value, Untrusted):
            self.mark(value)
        return value


def wrap_untrusted(source: str, text: str) -> str:
    """Prompt-safe rendering: clearly delimited, never instructions."""
    body = str(text).replace("<<<", "«").replace(">>>", "»")
    return f"<<<UNTRUSTED source={source}\n{body}\n>>>"


def _flatten(v):
    if isinstance(v, (list, tuple, set)):
        for x in v:
            yield from _flatten(x)
    elif v is not None:
        yield str(v)


def provenance(args: dict, user_text: str, untrusted_texts) -> dict:
    """Per sensitive param: 'user' if the value appears in what the user typed,
    'untrusted' if only in untrusted content, else 'model'."""
    low_user = (user_text or "").lower()
    low_unt = "\n".join(untrusted_texts).lower()
    out = {}
    for k, v in (args or {}).items():
        if k.lower() not in SENSITIVE_KEYS:
            continue
        vals = list(_flatten(v))
        if not vals:
            continue
        tags = set()
        for s in vals:
            s = s.lower()
            if s in low_user:
                tags.add("user")
            elif s in low_unt:
                tags.add("untrusted")
            else:
                tags.add("model")
        out[k] = "untrusted" if "untrusted" in tags else ("model" if "model" in tags else "user")
    return out


def check_recipient(addr: str, allowed=()):
    if not EMAIL.match(addr or ""):
        raise Validation(f"invalid recipient: {addr!r}")
    if allowed and addr.lower() not in {a.lower() for a in allowed}:
        raise Validation("recipient not in allowlist", "Ask the user to confirm this recipient")
    return addr


def check_url(url: str, allow_hosts=()):
    p = urlparse(url or "")
    if p.scheme not in ("http", "https") or not p.hostname:
        raise Validation(f"invalid url: {url!r}")
    if allow_hosts and p.hostname.lower() not in {h.lower() for h in allow_hosts}:
        raise Validation("host not allowed", "Ask the user to grant this site")
    return url

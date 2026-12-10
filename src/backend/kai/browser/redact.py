"""Redaction for anything the browser reports back to a model or UI (X-B4 logs). Best effort, deliberately greedy:
a false positive hides a harmless value, a miss leaks a credential."""
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

SENSITIVE_KEY = re.compile(r"(token|key|secret|passw|pwd|auth|session|sid|cookie|jwt|bearer|credential|signature|code)", re.I)
_KV = re.compile(r"(?i)\b([\w-]*(?:token|key|secret|passw(?:or)?d|pwd|auth|session|sid|cookie|credential)[\w-]*)\s*[=:]\s*[^\s&;,]+")
_BEARER = re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}")
_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\b")
MASK = "[redacted]"


def redact_text(text: str, limit: int = 300) -> str:
    t = _JWT.sub(MASK, text or "")
    t = _BEARER.sub(lambda m: f"{m.group(1)} {MASK}", t)
    t = _KV.sub(lambda m: f"{m.group(1)}={MASK}", t)
    return t[:limit]


def redact_url(url: str, limit: int = 300) -> str:
    try:
        p = urlsplit(url)
        q = urlencode([(k, MASK if SENSITIVE_KEY.search(k) else v) for k, v in parse_qsl(p.query, keep_blank_values=True)], safe="[]")
        user = "" if "@" not in p.netloc else p.netloc.rsplit("@", 1)[1]
        return urlunsplit((p.scheme, user or p.netloc, p.path, q, ""))[:limit]
    except ValueError:
        return MASK

"""What a note is about and when the user wants to do it (NT-5 / PNT-12). Plain rules, no model: the label must be stable and free."""
from __future__ import annotations

import datetime
import re

KINDS = ("blog", "study", "stock", "research", "app", "other")
_I = re.IGNORECASE
_BLOG = re.compile(r"\bblogs?\b", _I)
_STUDY = re.compile(r"\b(?:study|learn|course|revise|syllabus)\b", _I)
_STOCK = re.compile(r"\b(?:stocks?|shares?|equity|equities|nifty|sensex|nse|bse|ipo|mutual funds?)\b", _I)
_RESEARCH = re.compile(r"\b(?:research|investigate|look into|find out|explore|compare|deep research)\b", _I)
_APP = re.compile(r"\b(?:build|create|develop|make|write|code)\b.{0,30}\b(?:app|application|website|web app|tool|bot|api|script|service|plugin|extension)\b", _I)
_DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def classify_note(text: str) -> str:
    """blog | study | stock | research | app | other (first match wins, in that order)."""
    t = text or ""
    for kind, rx in (("blog", _BLOG), ("study", _STUDY), ("stock", _STOCK), ("app", _APP), ("research", _RESEARCH)):
        if rx.search(t):
            return kind
    return "other"


def parse_do_on(text: str, today: datetime.date | None = None) -> str:
    """The day a user named for starting ("tomorrow", "on friday", "next week", 2026-11-02) as YYYY-MM-DD, or '' when none."""
    t = (text or "").lower()
    today = today or datetime.date.today()
    iso = re.search(r"\b(20\d\d-\d\d-\d\d)\b", t)
    if iso:
        try:
            return datetime.date.fromisoformat(iso.group(1)).isoformat()
        except ValueError:
            return ""
    if re.search(r"\bnext week\b", t):
        return (today + datetime.timedelta(days=7 - today.weekday())).isoformat()
    if re.search(r"\btomorrow\b", t):
        return (today + datetime.timedelta(days=1)).isoformat()
    for i, name in enumerate(_DAYS):
        if re.search(rf"\b{name}\b", t):
            ahead = (i - today.weekday()) % 7 or 7
            return (today + datetime.timedelta(days=ahead)).isoformat()
    if re.search(r"\btoday\b", t):
        return today.isoformat()
    return ""

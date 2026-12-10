"""Wording helpers for notes taken in chat (NT-3 / PNT-03): strip the "take a note" lead, suggest what Kai may offer to start, read a yes or a no.

The tools themselves are the `thread_*` family in `kai.threads.tools` (PTR-22)."""

import re

from .kinds import classify_note

URL_REGEX = re.compile(r"https?://[^\s<>\"']+")


_PREFIX = re.compile(r"^\s*(?:please\s+)?(?:take|make|add|save|keep|write down)\s+(?:a\s+)?note(?:\s+(?:that|of|about|to self))?\s*[:,-]?\s*", re.IGNORECASE)
_BLOG = re.compile(r"\bblog\b", re.IGNORECASE)
_STUDY = re.compile(r"\b(?:study|learn|course)\b", re.IGNORECASE)
_YES = frozenset({"yes", "y", "yep", "yeah", "ok", "okay", "sure", "go", "go ahead", "do it", "start", "start it", "please do", "yes please", "haan", "হ্যাঁ"})
_NO = frozenset({"no", "n", "nope", "not now", "skip", "no thanks", "no thank you", "don't", "dont", "later", "না"})


def clean_note_text(text: str) -> str:
    """The note itself, without the words that asked for it ("take a note: ...")."""
    return _PREFIX.sub("", text or "", count=1).strip()


def suggest_action(text: str) -> str:
    """What Kai may offer to do with a note: its kind when there is something to start (blog, study, stock, research, app), else ''."""
    kind = classify_note(text)
    return "" if kind == "other" else kind


OFFER = {"blog": "write a technical blog on it", "study": "build a study course on it", "stock": "look into that stock", "research": "research it",
         "app": "start building it"}


def _norm(text: str) -> str:
    return re.sub(r"[.!?\s]+$", "", (text or "").strip().lower())


def is_confirm(text: str) -> bool:
    return _norm(text) in _YES


_NO_LEAD = re.compile(r"^(?:no|nope|not (?:now|today|yet)|later|skip|maybe later|tomorrow|next week|remind me|leave it)\b", re.IGNORECASE)


def is_decline(text: str) -> bool:
    t = _norm(text)
    return t in _NO or (len(t.split()) <= 10 and bool(_NO_LEAD.match(t)))

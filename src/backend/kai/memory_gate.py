"""H-M3: decide whether long-term memory is worth injecting for this message, and which rows."""
from __future__ import annotations

import re

_TOK = re.compile(r"[\wঀ-৿]+", re.U)

GREETINGS = frozenset("hi hello hey yo thanks thank ok okay cool bye good morning night".split())
ANCHORS = frozenset("i me my mine we our remember recall prefer preference favourite favorite birthday family friend wife husband son daughter project usual always".split())
MIN_SCORE, MIN_SCORE_DEGRADED, MAX_GAP, MAX_ITEMS = 0.35, 0.5, 0.25, 5


def wants_memory(query: str) -> bool:
    """Return False for pure greetings or < 2 content words with no anchor."""
    words = [w.lower() for w in _TOK.findall(query or "")]
    if not words:
        return False
    if all(w in GREETINGS for w in words):
        return False
    has_anchor = any(w in ANCHORS for w in words)
    content_words = [w for w in words if w not in GREETINGS]
    if len(content_words) < 2 and not has_anchor:
        return False
    return True


def select(cands: list[dict], degraded: bool) -> list[dict]:
    """Filter candidate memories by score threshold, gap to best score, and max items cap."""
    if not cands:
        return []
    min_score = MIN_SCORE_DEGRADED if degraded else MIN_SCORE
    filtered = [c for c in cands if c.get("score", 0.0) >= min_score]
    if not filtered:
        return []
    best_score = max(c.get("score", 0.0) for c in filtered)
    keep = [c for c in filtered if c.get("score", 0.0) >= best_score - MAX_GAP]
    return keep[:MAX_ITEMS]

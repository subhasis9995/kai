"""Matching a capture to what already exists (PTR-31): words, entities, links and the chat's focus, no model call.

Tiers (THR-5): >= 0.8 append to that thread; 0.5 to 0.8 keep it separate and offer "Add to T-12"; below that it is its own thread."""
from __future__ import annotations

import re

from .store import ThreadStore

APPEND, SUGGEST = 0.8, 0.5
_WORD = re.compile(r"[\w']+", re.UNICODE)
_STOP = frozenset("the and for with that this from have has had into about what when where which your you are was were will would should could can not but all any more some than then them they its it's our out how why who".split())


def tokens(text: str) -> set[str]:
    return {w for w in (x.lower().strip("'") for x in _WORD.findall(text or "")) if len(w) >= 3 and w not in _STOP}


def dice(a: set[str], b: set[str]) -> float:
    return 2 * len(a & b) / (len(a) + len(b)) if a and b else 0.0


def _doc(threads: ThreadStore, t: dict) -> tuple[set[str], list[str]]:
    note = threads.note(t["id"])
    first = next((e["text"] for e in threads.entries(t["id"], kind="capture", limit=1)), "")
    return tokens(f"{t['title']} {first[:300]} {' '.join(note['tags'])}"), note["urls"]


def score(threads: ThreadStore, t: dict, read: dict, focus: tuple[str, ...] = ()) -> float:
    """0..1 for one candidate thread against a capture's `read` (summary, entities, urls)."""
    words, urls = _doc(threads, t)
    if urls and set(urls) & set(read.get("urls") or []):
        return 1.0
    mine = tokens(read.get("summary") or "") | {w for e in read.get("entities", []) for w in tokens(e)}
    s = dice(mine, words)
    title = t["title"].lower()
    if any(e.lower() in title for e in read.get("entities", []) if len(e) > 2):
        s += 0.2
    if t["ref_label"] in focus:
        s += 0.15 if focus and focus[0] == t["ref_label"] else 0.08
    return min(1.0, round(s, 3))


def best(threads: ThreadStore, read: dict, *, focus: tuple[str, ...] = (), pursued_only: bool = False, k: int = 3) -> list[dict]:
    """The top candidates `[{ref, id, title, score, stage}]` above the suggestion floor, best first."""
    out = []
    for t in threads.list(limit=200):
        if pursued_only and t["stage"] != "pursued":
            continue
        s = score(threads, t, read, focus)
        if s >= SUGGEST:
            out.append({"ref": t["ref_label"], "id": t["id"], "title": t["title"], "score": s, "stage": t["stage"]})
    return sorted(out, key=lambda c: -c["score"])[:k]

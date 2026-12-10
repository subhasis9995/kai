"""Turn understanding (PI-50): read each chat message against the conversation before anything is routed or planned.

"howrah to puri bus service" then "ok, then train service?" - the second message alone has no places, so the router,
the freshness check and the brain all saw a context-free question (and a small model copied its previous reply).
`understand` turns a follow-up into one standalone request ("train service from Howrah to Puri") that every later
step uses; the raw message is still what the chat stores and shows.

Rules first, model only when needed (ADR-008 D1, L tier): no history or a self-contained message costs no call.
A bad or missing model reply falls back to the message plus the last user request, never to a guess."""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass

from .jsonx import first_json_object
from .llm import aw

log = logging.getLogger("kai.turn_intent")

KIND = "contextualize"
MAX_QUERY = 300
_LEAD = re.compile(r"^\s*(ok(ay)?|then|and|also|but|so|what about|how about|instead|same|again|more|another|else|"
                   r"why|which one|ar|tahole|tobe|আর|তাহলে|তবে)\b", re.I)
_REF = re.compile(r"\b(it|its|that|this|those|these|them|they|their|there|he|she|him|her|one|ones|same|above|previous|"
                  r"earlier|first|second|third|last)\b|ওটা|এটা|সেটা|ওখানে", re.I)
_LINE = re.compile(r"^(user|assistant):\s?(.*)$", re.S)


@dataclass
class Turn:
    text: str              # what the user typed
    query: str             # the standalone request every later step uses
    followup: bool = False

    @property
    def rewritten(self) -> bool:
        return self.query.strip() != self.text.strip()


def _turns(history: str) -> list[tuple[str, str]]:
    """(role, text) pairs from `ChatEngine._history`'s `role: content` lines (continuation lines join the turn above)."""
    out: list[tuple[str, str]] = []
    for line in str(history or "").splitlines():
        m = _LINE.match(line)
        if m:
            out.append((m.group(1), m.group(2)))
        elif out and line.strip():
            out[-1] = (out[-1][0], out[-1][1] + "\n" + line)
    return out


_SUMMARY = re.compile(r"^Earlier in this chat(?: \(summary\))?:\s*", re.I)


def summary_of(history: str) -> str:
    """AG-5: the rolling summary `ChatEngine._history` puts before the turns of a long chat ("Earlier in this chat (summary): ...").
    `_turns` drops it (it is not a role line); callers that read the conversation add it back as its own line."""
    head = []
    for line in str(history or "").splitlines():
        if _LINE.match(line):
            break
        head.append(line)
    text = "\n".join(head).strip()
    return _SUMMARY.sub("", text, count=1).strip() if _SUMMARY.match(text) else ""


def needs_context(text: str, history: str) -> bool:
    """A message that leans on the conversation: short, opens like a follow-up ("ok, then ..."), or points back ("that one")."""
    if not _turns(history):
        return False
    t = (text or "").strip()
    if not t or t.startswith("/"):
        return False
    return len(t.split()) <= 6 or bool(_LEAD.search(t)) or bool(_REF.search(t))


def _fallback(text: str, turns) -> str:
    last = next((c for r, c in reversed(turns) if r == "user"), "")
    return f"{text} (follow-up to: {last[:200]})" if last else text


async def understand(ask, text: str, history: str) -> Turn:
    """`ask(kind, prompt) -> str` is the chat's L-tier callable. Never raises."""
    t = (text or "").strip()
    if not needs_context(t, history):
        return Turn(t, t)
    turns = _turns(history)
    convo = "\n".join(f"{r}: {c[:400]}" for r, c in turns[-6:])
    prompt = f"Conversation so far:\n{convo}\n\nLatest user message: \"{t}\""
    query = ""
    try:
        raw = str(await aw(ask(KIND, prompt)) or "")
        d = first_json_object(raw, predicate=lambda o: "query" in o) or {}   # AG-14: not a greedy {.*}
        query = str(d.get("query") or "").strip()
    except Exception:  # noqa: BLE001 - understanding is an aid; a model outage must not block the answer
        log.debug("contextualize failed", exc_info=True)
    replies = {c.strip() for r, c in turns if r == "assistant"}
    if not query or len(query) > MAX_QUERY or query in replies:
        query = _fallback(t, turns)
    return Turn(t, query, followup=True)

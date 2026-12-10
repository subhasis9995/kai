"""One place that decides "that looks like a mistyped name of something I know" (the rule for the whole chat).

A person's typo must never end in "not found" or "I do not understand": Kai offers the closest names and asks. This module is the
shared matcher and the registry of name sources; the chat, the executor (a failing tool) and the card commands all call it.

    closest("reliancee", ["Reliance Industries", "Relaxo"])  -> ["Reliance Industries"]
    Suggesters.register("thread", provider); Suggesters.bind("thread_get", "thread")
    await Suggesters.hint("thread_get", {"key": "kafka nte"}) -> "Close matches ..."

Matching is local and cheap (no model, no network): ratio on the whole text, on each word, prefix and containment."""
from __future__ import annotations

import difflib
import inspect
import logging
import re
from collections.abc import Awaitable, Callable

log = logging.getLogger("kai.didyoumean")
Provider = Callable[[], "list[str] | Awaitable[list[str]]"]
_WORD = re.compile(r"[a-z0-9]+")
NOT_FOUND_CODES = frozenset({"NOT_FOUND", "NO_SOURCES", "STALE_REF"})


def _norm(s: str) -> str:
    return " ".join(_WORD.findall(str(s or "").lower()))


def _score(want: str, name: str) -> float:
    n = _norm(name)
    if not want or not n:
        return 0.0
    if want == n:
        return 1.0
    best = difflib.SequenceMatcher(None, want, n).ratio()
    if len(want) >= 4 and (n.startswith(want) or want in n):
        best = max(best, 0.85)
    if len(want) == len(n) and 3 <= len(want) <= 8 and " " not in want and " " not in n:   # letters of an acronym swapped (VMAB ~ BMAD)
        left = list(n)
        for ch in want:
            if ch in left:
                left.remove(ch)
        if len(left) <= 1 and sum(a == b for a, b in zip(want, n, strict=True)) >= 2:
            best = max(best, 0.72)
    ws = n.split()
    for w in want.split():                       # one misspelt word of a longer name ("motrs" -> "Tata Motors")
        if len(w) >= 4:
            best = max(best, *(difflib.SequenceMatcher(None, w, x).ratio() * 0.95 for x in ws)) if ws else best
    return best


def closest(text: str, names, n: int = 3, cutoff: float = 0.7) -> list[str]:
    """The known names that `text` is probably a mistyped form of, best first. [] when `text` already IS a known name (nothing to
    ask) or nothing is close."""
    want = _norm(text)
    seen = list(dict.fromkeys(str(x).strip() for x in names if str(x).strip()))
    if not want or any(_norm(x) == want for x in seen):
        return []
    scored = sorted(((_score(want, x), x) for x in seen), key=lambda p: (-p[0], p[1]))
    return [x for s, x in scored if s >= cutoff][:n]


def phrase_ask(typo: str, options: list[str]) -> str:
    if len(options) == 1:
        return f"I could not find **{typo}**. Did you mean **{options[0]}**? Reply **yes**, or tell me what you meant."
    lines = chr(10).join(f"{i}. {o}" for i, o in enumerate(options, 1))
    return f"I could not find **{typo}**. Did you mean one of these?{chr(10)}{chr(10)}{lines}{chr(10)}{chr(10)}Reply with the number or the name."


class Suggesters:
    """kind -> provider of known names; tool -> kinds whose names its arguments may carry. Providers may be sync or async and must be
    cheap; a provider that raises is skipped (a missing source never blocks the answer)."""

    def __init__(self):
        self._providers: dict[str, Provider] = {}
        self._bound: dict[str, list[str]] = {}

    def register(self, kind: str, provider: Provider) -> None:
        self._providers[kind] = provider

    def bind(self, tool: str, *kinds: str) -> None:
        self._bound[tool] = list(dict.fromkeys([*self._bound.get(tool, []), *kinds]))

    def kinds(self, tool: str) -> list[str]:
        return list(self._bound.get(tool, []))

    async def names(self, kind: str) -> list[str]:
        prov = self._providers.get(kind)
        if prov is None:
            return []
        try:
            out = prov()
            if inspect.isawaitable(out):
                out = await out
            return [str(x) for x in out or []]
        except Exception:  # noqa: BLE001 - a broken name source must never turn a failure into a crash
            log.debug("name source %s failed", kind, exc_info=True)
            return []

    async def near(self, tool: str, args: dict) -> list[tuple[str, list[str]]]:
        """[(typed text, [close known names])] for every text argument of `tool` that is nearly, not exactly, a known name."""
        out = []
        for kind in self.kinds(tool):
            names = await self.names(kind)
            for v in (args or {}).values():
                if isinstance(v, str) and 2 < len(v) <= 80:
                    found = closest(v, names)
                    if found:
                        out.append((v, found))
        return out

    async def hint(self, tool: str, args: dict) -> str:
        """Text appended to a failed tool's error so the model asks "did you mean ...?" instead of giving up. "" = nothing close."""
        near = await self.near(tool, args)
        if not near:
            return ""
        parts = "; ".join(f"'{t}' -> {', '.join(repr(o) for o in opts)}" for t, opts in near)
        return (f" Close matches: {parts}. The user probably mistyped: do NOT say you cannot find or understand it - ask "
                "\"Did you mean <closest>?\" and continue once they confirm.")


_TERM = re.compile(r"(?i)^(?:what(?:'s| is| are)|who is|define|explain|tell me about|about|meaning of|search for|find)\s+(?:the\s+)?")


def term_of(question: str) -> str:
    """The thing a definition step was about: "what is VMAB" -> "VMAB". "" for any other question (a route, a price, a list): an empty
    answer to those is a real "none", not a mistyped name."""
    q = str(question or "").strip()
    if not _TERM.match(q):
        return ""
    term = " ".join(_TERM.sub("", q).strip(" ?.!").split())
    return term[:60] if 0 < len(term.split()) <= 4 else ""


def acronyms(*texts: str) -> list[str]:
    """Capitalised abbreviations seen in the text (BMAD, RAG, MCP): names the user may have meant by a scrambled one."""
    return list(dict.fromkeys(w for t in texts for w in re.findall(r"\b[A-Z][A-Z0-9]{2,7}\b", str(t or ""))))

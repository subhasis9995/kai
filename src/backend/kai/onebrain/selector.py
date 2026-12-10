"""Capability selection (PO-13, SPEC-onebrain OB-3): which few capabilities does this request need?

Score per healthy capability = pinned hint (always first) + trigger match (meaning patterns, en + bn, weighted by how specific the
capability is) + lexical overlap with its name/description/examples (IDF-weighted) + optional embedding similarity + learned prior.
The brain shows the planner/loop the top-k plus the always-on research tools instead of ~100 flat tool lines.

Never raises: a broken embedder is skipped; with nothing matched, the always-on tools are still offered."""
from __future__ import annotations

import logging
import math
import re
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field

from .catalog import ALWAYS_ON, Catalog

log = logging.getLogger("kai.onebrain.selector")
_TOK = re.compile(r"[\wঀ-৿]+", re.U)   # Bengali vowel signs are not \w: keep a Bengali word whole
_STOP = frozenset("a an the to of in on for and or is are am be me my i you your it this that what how do does did can could please "
                  "with from at by about give tell show some any".split())
TOP_K = 12
STRONG_MARGIN = 1.5
LEX_CAP = 1.5   # word overlap breaks ties; it must never outvote a meaning trigger


def tokens(text: str) -> list[str]:
    return [t for t in _TOK.findall((text or "").lower()) if t not in _STOP and len(t) > 1]


FAMILY = {"host_query": "host", "host_shell": "host"}   # capabilities that are picked together (brain.AGENT_TOOLS pins the family)


@dataclass
class Pick:
    name: str
    score: float
    why: str = ""


@dataclass
class Selection:
    picks: list[Pick] = field(default_factory=list)
    pinned: tuple = ()

    @property
    def names(self) -> list[str]:
        return [p.name for p in self.picks]

    @property
    def top(self) -> str | None:
        return self.picks[0].name if self.picks else None

    @property
    def strong(self) -> bool:
        """The top pick was pinned, or matched a trigger and clearly beats the runner-up: safe for a rule plan."""
        if not self.picks:
            return False
        if self.picks[0].name in self.pinned:
            return True
        first = self.picks[0]
        fam = FAMILY.get(first.name, first.name)   # PCH-01: a runner-up from the same family (host_query/host_shell) is not a rival
        second = next((p.score for p in self.picks[1:] if FAMILY.get(p.name, p.name) != fam), 0.0)
        return "trigger" in first.why and first.score - second >= STRONG_MARGIN

    def as_meta(self) -> dict:
        return {"picked": [{"name": p.name, "score": round(p.score, 2), "why": p.why} for p in self.picks[:6]], "strong": self.strong}


def _matches_negative(query: str, phrases: Iterable[str]) -> bool:
    q_norm = (query or "").lower()
    for p in phrases:
        clean = str(p).strip().lower()
        if not clean:
            continue
        pat = r"\b" + re.escape(clean) + r"\b"
        if re.search(pat, q_norm, re.IGNORECASE):
            return True
    return False


class Selector:
    def __init__(self, catalog: Catalog, embed: Callable[[str], list[float]] | None = None):
        self.catalog = catalog
        self.embed = embed
        self._vec: dict[tuple[str, str], list[float]] = {}
        self._tag: str | None = None
        self._compiled: dict[str, list[tuple[re.Pattern, float]]] = {}
        self._idf: dict[str, float] = {}
        self._toks: dict[str, set[str]] = {}
        self.refresh()

    def refresh(self) -> None:
        caps = self.catalog.all()
        self._toks = {c.name: set(tokens(c.text())) for c in caps}
        n = max(1, len(caps))
        df: dict[str, int] = {}
        for ts in self._toks.values():
            for t in ts:
                df[t] = df.get(t, 0) + 1
        self._idf = {t: math.log(1 + n / d) for t, d in df.items()}
        self._compiled = {}
        for c in caps:
            pats = []
            for t in c.triggers:
                src, weight = t if isinstance(t, tuple) else (t, c.strength)
                try:
                    pats.append((re.compile(src, re.I | re.U), float(weight)))
                except re.error:
                    log.warning("bad trigger for %s: %s", c.name, src)
            self._compiled[c.name] = pats
        self._vec = {}
        self._tag = None

    async def warm(self, aembed: Callable[[str], Awaitable[tuple[str, list[float]]]]) -> None:
        from ..memory import is_fallback_tag  # noqa: PLC0415 - breaks cycle with memory
        for c in self.catalog.all():
            if self._tag and (self._tag, c.name) in self._vec:
                continue
            try:
                res = await aembed(c.text())
                if not isinstance(res, tuple) or len(res) != 2:
                    continue
                tag, v = res
                if is_fallback_tag(tag):
                    break
                self._tag = tag
                self._vec[(tag, c.name)] = v
            except Exception:
                log.debug("warm embed failed for %s", c.name, exc_info=True)
                break

    @staticmethod
    def _cos(a, b) -> float:
        if not a or not b or len(a) != len(b):
            return 0.0
        num = sum(x * y for x, y in zip(a, b, strict=False))
        den = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
        return num / den if den else 0.0

    def select(self, query: str, hints: Iterable[str] = (), k: int = TOP_K, *, always_on: bool = True, include_unhealthy: bool = False, qv: tuple[str, list[float]] | None = None) -> Selection:
        """`include_unhealthy` scores capabilities that are not available too - only to tell the user honestly what is missing."""
        hints = tuple(h for h in hints if self.catalog.get(h) is not None)
        q = (query or "").strip()
        qt = tokens(q)
        picks: list[Pick] = []
        for c in self.catalog.all(healthy_only=not include_unhealthy):
            if c.name not in hints and c.negative_phrases and _matches_negative(q, c.negative_phrases):
                continue
            score, why = 0.0, []
            if c.name in hints:
                score += 1000 - hints.index(c.name)
                why.append("hint")
            weights = sorted((w for p, w in self._compiled.get(c.name, ()) if p.search(q)), reverse=True)
            if weights:
                score += weights[0] + 0.5 * (len(weights) - 1)
                why.append("trigger")
            if qt:
                ct = self._toks.get(c.name, set())
                lex = sum(self._idf.get(t, 0.0) for t in qt if t in ct) / math.sqrt(len(qt) + 2)
                if lex:
                    score += min(lex, LEX_CAP)
                    why.append("words")
            if qv is not None and self._tag is not None and qv[0] == self._tag:
                cv = self._vec.get((self._tag, c.name))
                if cv is not None:
                    sim = self._cos(qv[1], cv)
                    if sim > 0.3:
                        score += min(1.0, 3 * (sim - 0.3))
                        why.append("meaning")
            if score > 0:
                score += (c.prior - 0.5)   # learned: capabilities that worked for the user rise, failing ones sink
                picks.append(Pick(c.name, score, "+".join(why)))
        picks.sort(key=lambda p: -p.score)
        picks = picks[:k]
        if always_on:
            have = {p.name for p in picks}
            for name in ALWAYS_ON:
                c = self.catalog.get(name)
                if name not in have and c is not None and c.healthy:
                    picks.append(Pick(name, 0.0, "always"))
        return Selection(picks, hints)

    def rank(self, query: str, k: int = TOP_K) -> list[str]:
        """`routing_eval.score` selector shape: names best first, no always-on padding."""
        return self.select(query, self.hints_for(query), k, always_on=False).names

    @staticmethod
    def hints_for(text: str) -> tuple:
        from .request import parse_hints  # noqa: PLC0415 - tiny, avoids an import cycle with request
        return parse_hints(text)[1]

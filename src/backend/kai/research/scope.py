"""Scope stage for deep research (R-1 / PR-04): clean the topic, pick a lens and a depth. Rules only: no model call is needed to start a job."""
from __future__ import annotations

import re
from dataclasses import dataclass

LENSES = ("market", "academic", "explainer")
DEPTHS = ("quick", "standard", "deep")
# depth -> (max questions incl. gap questions, pages read per question, gap rounds)
PRESETS = {"quick": (4, 3, 0), "standard": (8, 4, 1), "deep": (12, 5, 2)}

_LEAD = re.compile(
    r"^\s*(?:hey|hi|hello|please|kai|ok|okay)?[\s,]*(?:can you |could you |i want you to |i need you to )?"
    r"(?:do|run|make|perform|conduct|give me|prepare|write|create|build|start)?\s*(?:me\s+)?(?:an?\s+)?"
    r"(?:(?:deep|detailed|thorough|full|complete|phd(?:[- ]level)?|in[- ]depth|comprehensive|competitor|competitive|market|academic|literature)\s+)*"
    r"(?:research(?:\s+report)?|analysis|review|investigation|study|report|deep\s+dive)"
    r"(?:\s+(?:and\s+(?:report|analysis))?)?\s*(?:on|about|into|of|for|regarding)?\s*",
    re.I,
)
_LEAD2 = re.compile(r"^\s*(?:please\s+)?(?:research|investigate|deep[- ]dive(?:\s+into)?|dig\s+into|tell\s+me\s+everything\s+(?:about|on)|explain\s+everything\s+about|"
                    r"everything\s+(?:about|on)|find\s+out\s+everything\s+about|i\s+want\s+to\s+know\s+everything\s+about)\s+", re.I)
_DEPTH_LEAD = re.compile(r"^(?:an?\s+)?(?:quick|brief|short|detailed|thorough|deep|in[- ]depth|full|complete)\s+(?:overview|summary|look|research|study|analysis|review|dive|report)\s+(?:of|on|about|into)\s+", re.I)
_BN_TAIL = re.compile(r"\s*(?:সম্পর্কে\s+(?:গভীর\s+)?গবেষণা\s+করো|নিয়ে\s+গবেষণা\s+করো|গবেষণা\s+করো|বিশ্লেষণ\s+করো)\W*$")
_INJECT = re.compile(r"(ignore (?:all |any |the )?(?:previous|above|prior)|system prompt|disregard|reveal your)", re.I)
_MARKET = re.compile(r"\b(competitors?|competitive|competition|market|pricing|price|vs\.?|versus|alternatives?|landscape|swot|go[- ]to[- ]market|industry|players|market share|"
                     r"business model|startups?)\b", re.I)
_ACADEMIC = re.compile(r"\b(phd|literature|paper|papers|academic|scholarly|peer[- ]reviewed|survey of|state of the art|sota|theor(?:y|ies)|hypothesis|methodology|"
                       r"research gaps?|systematic review)\b", re.I)
_QUICK = re.compile(r"\b(quick|brief|short|overview|summary|tl;?dr)\b", re.I)
_DEEP = re.compile(r"\b(deep|thorough|exhaustive|comprehensive|everything|phd|in[- ]depth|full|complete)\b", re.I)


@dataclass
class ResearchScope:
    topic: str
    lens: str = "explainer"
    depth: str = "standard"

    def limits(self) -> tuple[int, int, int]:
        return PRESETS[self.depth]


def clean_topic(text: str) -> str:
    t = _INJECT.sub("", (text or "").strip())
    t = _BN_TAIL.sub("", t).strip()
    for rx in (_LEAD2, _LEAD, _DEPTH_LEAD):
        stripped = rx.sub("", t, count=1).strip()
        if stripped:
            t = stripped
    return " ".join(t.split()).strip(" .?!:,")[:300] or " ".join((text or "").split())[:300]


def detect_lens(text: str) -> str:
    t = text or ""
    market, academic = len(_MARKET.findall(t)), len(_ACADEMIC.findall(t))
    if academic > market:
        return "academic"
    return "market" if market else "explainer"


def detect_depth(text: str) -> str:
    t = text or ""
    if _QUICK.search(t) and not _DEEP.search(t):
        return "quick"
    return "deep" if _DEEP.search(t) else "standard"


def scope_research(text: str, lens: str = "", depth: str = "") -> ResearchScope:
    """`lens` / `depth` override what the words suggest (the page and the tool pass them); unknown values fall back to detection."""
    topic = clean_topic(text)
    return ResearchScope(
        topic=topic,
        lens=lens if lens in LENSES else detect_lens(text),
        depth=depth if depth in DEPTHS else detect_depth(text),
    )

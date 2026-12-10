"""PSK-11: is a skill even needed? Decided from the request and the catalog alone (no model call), before Claude is asked to write anything.

Outcomes:
  exists_skill    an active skill already covers it: offer to run or change that one
  disabled_skill  a switched-off skill covers it: offer to enable it
  tool_covers     a built-in tool or agent already does it: no skill
  one_off         a single job, not a repeated procedure: do it, offer to save it afterwards
  unclear         too little to act on: ask what the skill should do
  new             go on and draft one"""
import re
from dataclasses import dataclass

from ..onebrain.brain import CHAT_JOBS, RULE_AGENTS
from ..onebrain.catalog import SKILL, Catalog
from ..onebrain.selector import Selector

SKILL_MIN = 1.0   # same bar as Brain.SKILL_MIN: a skill must match this well before it counts as "already there"
GENERIC = ("reply", "web_search", "read_page")   # matching these says nothing: every request "could" use them
# Only whole-job capabilities mean "Kai already does this": a research / blog / course / stock / build job. A building block that
# merely matches (host_query, mail_search, routine_create) is exactly what a skill is made of, so it never blocks a new skill.
WHOLE_JOBS = (frozenset(CHAT_JOBS) | frozenset(RULE_AGENTS)) - {"thread_capture", "skill_author"}   # a note is not a finished job

_LEAD = re.compile(
    r"^\s*(?:(?:please|kindly|hey|ok|okay)[ ,]+)*(?:(?:can|could|would) you\s+)?"
    r"(?:(?:i\s+(?:want|need|would like)(?:\s+to\s+(?:have|make|create|build|add))?)|(?:let'?s|lets)\s+(?:make|create|build|add)|"
    r"(?:create|make|build|write|add|author|set up|setup|design|generate|new)(?:\s+me)?)\s*"
    r"(?:(?:a|an|the|one)\s+)?(?:new\s+|custom\s+|reusable\s+)?skills?\b\s*(?:(?:that|which|to|for|called|named|about|so that)\b|[:,\-])?\s*",
    re.IGNORECASE)
_RECURRING = re.compile(
    r"\b(?:every|each|whenever|always|from now on|each time|every time|daily|weekly|monthly|hourly|regularly|routine|recurring|"
    r"next time|in future|in the future|again and again|repeatedly|reusable)\b", re.IGNORECASE)
_ONE_OFF = re.compile(
    r"\b(?:just once|just this once|once only|only once|one[- ]time|one[- ]off|this once|right now|just now|only today|today only|"
    r"just this|for this one|this one time)\b", re.IGNORECASE)


@dataclass
class Need:
    verdict: str
    capability: str = ""
    message: str = ""


def strip_lead(text: str) -> str:
    """The subject of the request, without the words that asked for a skill ("make me a skill that ...")."""
    return _LEAD.sub("", text or "", count=1).strip()


def _words(text: str) -> int:
    return len(re.findall(r"\w+", text))


def check_need(text: str, catalog: Catalog, embed=None) -> Need:
    subject = strip_lead(text)
    if _words(subject) < 3:
        return Need("unclear", message="What should the skill do, and when should it be used? One or two sentences is enough.")
    sel = Selector(catalog, embed)
    s1 = sel.select(subject, always_on=False)
    picks = [p for p in s1.picks if p.name not in GENERIC]
    if picks:
        top = picks[0]
        best_skill = next((p for p in picks if (c := catalog.get(p.name)) is not None and c.kind == SKILL), None)
        if best_skill is not None and best_skill.score >= SKILL_MIN and (best_skill is top or not s1.strong):
            short = best_skill.name.split(":", 1)[1]
            return Need("exists_skill", best_skill.name, f"You already have a skill for this: `{short}`. Do you want to run it, or change it?")
        if top.name in WHOLE_JOBS and s1.strong:
            return Need("tool_covers", top.name, f"Kai already does this with `{top.name}`, so no skill is needed. Just ask for it.")
    wide = [p for p in sel.select(subject, always_on=False, include_unhealthy=True).picks if p.name not in GENERIC]
    off = next((p for p in wide if (c := catalog.get(p.name)) is not None and c.kind == SKILL and not c.healthy), None)
    if off is not None and off.score >= SKILL_MIN:
        short = off.name.split(":", 1)[1]
        return Need("disabled_skill", off.name, f"You have a skill for this, `{short}`, but it is switched off. Enable it instead?")
    if _ONE_OFF.search(text) and not _RECURRING.search(text):
        return Need("one_off", message="That sounds like a job to do once, not a repeated procedure, so a skill is not needed. "
                                       "I can do it now; say so if you still want it saved as a skill.")
    return Need("new")

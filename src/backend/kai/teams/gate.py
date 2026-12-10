"""PTM-32: is a team worth it? (SPEC-teams TM-G1). Deterministic, no model call; the default is a single agent.

A team only pays when the work splits into independent parts or needs an independent critic. Linear tasks (write one email, answer one
question) never get one. The user can always force it (`/team`) or refuse it ("do it yourself", `/team off`)."""
from __future__ import annotations

import re
from dataclasses import dataclass

DIY = re.compile(r"\b(?:do it yourself|just do it|by yourself|no team|without (?:a )?team|single agent|don'?t use (?:a )?team|you alone)\b", re.IGNORECASE)
BRAINSTORM = re.compile(r"\b(?:brainstorm\w*|ideate|ideas? (?:for|on|about)|come up with (?:some |several |a few )?ideas)\b", re.IGNORECASE)
DEBATE = re.compile(r"\b(?:debate|argue (?:both|each|the two) sides?|make the case for (?:each|both)|steel-?man)\b", re.IGNORECASE)
COMPARE = re.compile(r"\b(?:compare|versus|vs\.?|pros and cons|trade-?offs?|which (?:one )?is better|weigh (?:up )?(?:the )?options|evaluate (?:these |the |all )?(?:options|alternatives|approaches))\b", re.IGNORECASE)
MULTI = re.compile(r"\b(?:several|multiple|many|different|various|a few|3|4|5|three|four|five)\s+(?:\w+\s+)?(?:angles?|perspectives?|options?|approaches|alternatives|ideas|lenses|viewpoints|opinions)\b", re.IGNORECASE)
CRITIC = re.compile(r"\b(?:independent(?:ly)? (?:review|critic)|devil'?s advocate|red[- ]team|second opinion)\b", re.IGNORECASE)
REVIEW = re.compile(r"\b(?:review|audit|critique)\b", re.IGNORECASE)
RESEARCH_VERB = re.compile(r"\b(?:research|investigate|analy[sz]e|study|look into|find out about|evaluate|assess|weigh)\b", re.IGNORECASE)
LIST3 = re.compile(r"\b[\w+#.-]+(?:\s*,\s*[\w+#.-]+){1,}\s*(?:,|and|or)\s+[\w+#.-]+\b", re.IGNORECASE)
MIN_WORDS = 5


@dataclass
class Gate:
    mode: str                # "single" | "team"
    reason: str
    playbook: str = ""       # a hint for the planner: "brainstorm" | "review" | "research" | ""


def decide_gate(text: str, *, forced: bool | None = None, owned_job: str = "") -> Gate:
    """`forced` True = `/team`, False = `/team off`; `owned_job` = a dedicated job (research, study, blog, build) already owns this request."""
    t = " ".join((text or "").split())
    if forced is False or DIY.search(t):
        return Gate("single", "you asked for one agent")
    if owned_job:
        return Gate("single", f"`{owned_job}` already has its own flow")
    hint = "decision" if DEBATE.search(t) else "brainstorm" if BRAINSTORM.search(t) else ("review" if REVIEW.search(t) and (MULTI.search(t) or CRITIC.search(t)) else "")
    if forced:
        return Gate("team", "you asked for a team", hint)
    if len(t.split()) < MIN_WORDS:
        return Gate("single", "too small to split up")
    if DEBATE.search(t):
        return Gate("team", "a real argument between two sides is the best way to settle this", "decision")
    if BRAINSTORM.search(t):
        return Gate("team", "brainstorming gains from several independent angles", "brainstorm")
    if CRITIC.search(t) or (REVIEW.search(t) and MULTI.search(t)):
        return Gate("team", "it needs independent critics", "review")
    if COMPARE.search(t) and (MULTI.search(t) or LIST3.search(t)):
        return Gate("team", "several options can be researched in parallel and then judged", "brainstorm")
    if MULTI.search(t) and RESEARCH_VERB.search(t):
        return Gate("team", "several independent angles to research", "research")
    if RESEARCH_VERB.search(t) and LIST3.search(t) and len(t.split()) >= 10:
        return Gate("team", "several independent things to research", "research")
    return Gate("single", "one agent can do this")

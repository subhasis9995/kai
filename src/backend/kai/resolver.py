"""Entity resolver for chat commands (analysis P1-3): a site/brand name the user typed may be misspelt. Instead of acting on it
blindly, ask the model whether it looks like a typo, ground the guess with one web search, and return a question to confirm.
Never invents a domain: a domain is kept only when it appears in the search results. No hard-coded site lists."""
from __future__ import annotations

import difflib
import json
import logging
import re

from pydantic import BaseModel, Field

from .llm import aw
from .tools_registry import Risk, Tool, Untrusted
from .xcall import xcall

log = logging.getLogger("kai.resolver")

_PROMPT = (
    "Analyze this web browsing goal from a user: \"{goal}\"\n\n"
    "Identify if a website, service, company or store name in the goal looks like a misspelling of a real, well-known one. "
    "Do NOT flag ordinary search words, product names or correctly spelled sites.\n"
    "{known}"
    "Respond ONLY with JSON. Likely typo: "
    "{{\"has_typo\": true, \"typo\": \"<misspelt word>\", \"corrected\": \"<real name>\", \"corrected_goal\": \"<goal with the name fixed>\"}} "
    "Otherwise: {{\"has_typo\": false}}"
)


def _json(raw) -> dict:
    m = re.search(r"\{.*\}", str(raw), re.S)
    try:
        d = json.loads(m.group(0)) if m else {}
    except ValueError:
        d = {}
    return d if isinstance(d, dict) else {}


async def _ground(search, corrected: str) -> tuple[str, str]:
    """One web search for the corrected name -> (official-looking domain seen in the results, evidence line). ('', '') offline."""
    if search is None:
        return "", ""
    try:
        items = await xcall(search, corrected, 5) or []
    except Exception:  # noqa: BLE001 - offline / search down: degrade to asking, never to guessing
        log.debug("resolver search failed", exc_info=True)
        return "", ""
    key = re.sub(r"[^a-z0-9]", "", corrected.lower())
    for it in items:
        host = re.sub(r"^https?://(www\.)?", "", str(it.get("url", "")).lower()).split("/")[0]
        if key and key in re.sub(r"[^a-z0-9]", "", host.split(":")[0].rsplit(".", 1)[0]):
            return host, str(it.get("title", ""))[:120]
    return "", ""


async def resolve_goal(llm, search, goal: str, known: str = "") -> dict | None:
    """None = nothing to ask; {"unavailable": True, ...} = the model could not check; else {typo, corrected, domain, corrected_goal, grounded, evidence}."""
    if not goal or llm is None:
        return None
    hint = f"Names this user already confirmed (treat as correct):\n{known}\n" if known else ""
    try:
        d = _json(await aw(llm("chat", _PROMPT.format(goal=goal, known=hint))))
    except Exception:  # noqa: BLE001 - model outage: say so (PI-22), never act on a name nobody could check
        log.debug("typo analysis failed", exc_info=True)
        return {"unavailable": True, "original": goal}
    typo, corrected = str(d.get("typo") or "").strip(), str(d.get("corrected") or "").strip()
    if not (d.get("has_typo") and typo and corrected) or typo.lower() == corrected.lower():
        return None
    cg = str(d.get("corrected_goal") or "").strip() or re.sub(rf"\b{re.escape(typo)}\b", corrected, goal, flags=re.I)
    domain, evidence = await _ground(search, corrected)
    return {"original": goal, "typo": typo, "corrected": corrected, "corrected_goal": cg,
            "domain": domain, "grounded": bool(domain), "evidence": evidence}


_YES = re.compile(r"^(yes|y|yeah|yep|ok|okay|sure|go ahead|do it|correct|right)\b[\s.!]*$", re.I)
_NO = re.compile(r"^(no|n|nope|nah)\b[\s.!]*$", re.I)
_CLASSIFY = (
    "The assistant asked the user: \"{question}\"\n"
    "The user replied: \"{reply}\"\n"
    "Is the reply (a) accepting the suggestion, (b) rejecting it and giving a different value, (c) an unrelated message?\n"
    "Respond ONLY with JSON: {{\"answer\": \"accept\"|\"reject\"|\"unrelated\", \"value\": \"<new value if reject, else empty>\"}}"
)


async def classify_reply(llm, question: str, reply: str, target: str = "") -> dict:
    """Interpret the user's answer to a pending confirm question, any phrasing ("yes", "yes but mobiles", "no, flipkart", "i meant Meesho")."""
    try:
        d = _json(await aw(llm("chat", _CLASSIFY.format(question=question, reply=reply))))
    except Exception:  # noqa: BLE001 - model down: a bare yes/no is still understood without it
        d = {"answer": "accept"} if _YES.match(reply.strip()) else {"answer": "reject"} if _NO.match(reply.strip()) else {}
    ans = d.get("answer") if d.get("answer") in ("accept", "reject", "unrelated") else "unrelated"
    return {"answer": ans, "value": str(d.get("value") or "").strip()}


# ---- other entities (PI-21): a sender, person or file name the user typed, matched against names we already know

def resolve_entity(name: str, candidates, cutoff: float = 0.8) -> dict | None:
    """None = nothing to ask (exact known name, nothing close, or two equally close names - never pick one for the user).
    Else {"entity", "suggestion"}. Candidates come from memory and the chat (profile, aliases, senders in the last card), so no
    network is needed."""
    want = " ".join(str(name or "").split()).lower()
    names = list(dict.fromkeys(str(c).strip() for c in candidates if str(c).strip()))
    if not want or any(c.lower() == want for c in names):
        return None
    scored = sorted(((difflib.SequenceMatcher(None, want, c.lower()).ratio(), c) for c in names), reverse=True)
    if not scored or scored[0][0] < cutoff or (len(scored) > 1 and scored[1][0] >= cutoff and scored[1][0] > scored[0][0] - 0.05):
        return None
    return {"entity": name, "suggestion": scored[0][1]}


# ---- a resolver tool for the browser agent (PI-23)

def register_resolver_tool(registry, search, probe=None):
    """`resolve_site(name)`: lists the sites a web search returns for a name, so the agent stops guessing domains. Registered
    only when a search backend exists (ADR-008 D5): a tool that cannot search would only invent answers."""
    class Args(BaseModel):
        name: str = Field(description="A site, brand or store name, possibly misspelt, e.g. 'messo'")

    async def handler(name: str):
        try:
            items = await xcall(search, name, 5) or []
        except Exception as e:  # noqa: BLE001
            return Untrusted("resolve_site", f"search failed: {type(e).__name__}")
        lines = []
        for it in items[:5]:
            host = re.sub(r"^https?://(www\.)?", "", str(it.get("url", "")).lower()).split("/")[0]
            lines.append(f"{host} - {str(it.get('title', ''))[:100]}")
        return Untrusted("resolve_site", "\n".join(lines) or "no results")

    registry.register(
        Tool("resolve_site", "Look up the real website for a (possibly misspelt) name via web search. Use this instead of guessing a domain.",
             Args, Risk.READ, handler, idempotent=True, untrusted_output=True),
        replace=True, probe=probe or (lambda: search is not None),
        degraded_reason="no web search backend is configured, so site names cannot be looked up")

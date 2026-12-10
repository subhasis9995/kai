"""Delegation policy (DB-X5): which worker should take a task - the local tool loop, the Claude Code delegate, the browser
or the desktop. Deterministic keyword cues plus what is REALLY available (a tool absent from the registry means that
worker is skipped, never faked). Returns the choice with a plain-language reason, shown in the plan."""
import re

_DESKTOP = re.compile(r"\b(on my (computer|desktop|screen|pc|laptop)|notepad|excel window|open (the )?(app|application|calculator|file explorer)|"
                      r"click (on )?the|desktop app|my desktop)\b", re.I)
_BROWSER = re.compile(r"\b(website|web ?site|web page|webpage|url|https?://|browse|log ?in to|sign ?in to|fill (in |out )?(the |a )?form|"
                      r"book (a |the )?(flight|ticket|hotel|table)|search the web|order (it|online)|checkout|add to cart)\b", re.I)
_CODE = re.compile(r"\b(refactor|codebase|repo(sitory)?|unit tests?|migrate|rewrite|implement|stack trace|pull request|source code|"
                   r"multi-?file|fix the bug in|port (it |this )?to)\b", re.I)
_RISKY = re.compile(r"\b(pay|transfer|send money|purchase|buy|delete|remove all|wipe|email .* to|send (an? )?(email|message)|submit|post)\b", re.I)

WORKERS = ("local", "browser", "delegate", "desktop")
TOOLS = {"browser": "browser_open", "delegate": "delegate", "desktop": "desktop_perceive"}
WHY = {
    "browser": "this needs a real website, so the browser worker takes it",
    "delegate": "this is multi-file code work, so it is handed to Claude Code",
    "desktop": "this acts on an app on your computer, so the desktop worker takes it",
}


def capabilities(registry) -> dict:
    """Which workers can really run right now (the registry only holds tools whose capability probe passed)."""
    return {"local": True, **{w: registry.has(t) for w, t in TOOLS.items()}}


def choose_worker(task: str, caps: dict) -> dict:
    text = task or ""
    wanted = [w for w, rx in (("desktop", _DESKTOP), ("browser", _BROWSER), ("delegate", _CODE)) if rx.search(text)]
    skipped, chosen = [], "local"
    for w in wanted:   # cue order = specificity: on-screen apps, then the web, then code
        if caps.get(w):
            chosen = w
            break
        skipped.append({"worker": w, "reason": f"{w} tools are not available"})
    risky = bool(_RISKY.search(text)) and chosen != "local"
    why = WHY.get(chosen, "no special tools are needed, so the local assistant answers it directly")
    if skipped and chosen == "local":
        why = f"{skipped[0]['worker']} would suit this but it is not available, so the local assistant tries it"
    if risky:
        why += "; it looks like it changes something, so approval will be requested before the step runs"
    return {"worker": chosen, "why": why, "skipped": skipped, "needs_review": risky}

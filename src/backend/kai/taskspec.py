"""Deterministic check that a build-an-app request carries enough to plan: a platform and a purpose.

The clarification loop in chat relies on a model to judge "clear"; this is the rule-based floor under it, so a request such as
"Create a app" can never become a task (or burn fix rounds on an empty diff) when nothing says where it runs or what it does."""
from __future__ import annotations

import re

DETAILS_MARK = "Details given by the user:"
ANSWER_MARK = " Answer: "

_APP_REQUEST = re.compile(r"\b(create|build|make|develop|design|write|code|generate)\b[^.\n]{0,40}\b(app|apps|application|applications)\b", re.I)
_PLATFORM = re.compile(
    r"\b(android|ios|iphone|ipad|web|website|webapp|browser|windows|macos|mac|linux|desktop|cli|command[- ]line|terminal|"
    r"flutter|react|kotlin|swift|pwa|electron|streamlit|flask|django|fastapi|next\.?js|node|python|java|rust|go|tauri|"
    r"mobile|tablet|chrome extension|telegram|slack|discord)\b", re.I)
_FILLER = frozenset(
    "create build make develop design write code generate app apps application applications a an the my me for in on to with of "
    "please new simple basic some i want need would like using that which can should it is be and or want to just go ahead".split())


def _own_words(text: str) -> str:
    """The request plus only the user's ANSWERS (the assistant's questions would otherwise count as detail)."""
    head, _, tail = str(text or "").partition(DETAILS_MARK)
    answers = [ln.split(ANSWER_MARK, 1)[1] for ln in tail.splitlines() if ANSWER_MARK in ln]
    return " ".join([head, *answers])


def is_app_request(text: str) -> bool:
    return bool(_APP_REQUEST.search(str(text or "").partition(DETAILS_MARK)[0]))


def missing_details(text: str) -> list[str]:
    """[] when the request is not an app request or has both; else a subset of ["platform", "purpose"]."""
    if not is_app_request(text):
        return []
    body = _own_words(text)
    missing = []
    if not _PLATFORM.search(body):
        missing.append("platform")
    rest = _PLATFORM.sub(" ", body)
    if not [w for w in re.findall(r"[a-z][a-z0-9+#]+", rest.lower()) if w not in _FILLER]:
        missing.append("purpose")
    return missing


def question_for(missing: list[str]) -> str:
    if "platform" in missing:
        return "What platform or device do you want the app for (for example Android, iOS, web or desktop)?"
    return "What should the app do? Give the idea and the key features you need."


def not_enough_message(missing: list[str]) -> str:
    what = " and ".join({"platform": "the platform", "purpose": "what the app should do"}[m] for m in missing)
    return f"Not enough to build an app yet: {what} {'is' if len(missing) == 1 else 'are'} missing. Tell me and ask again."

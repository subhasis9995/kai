"""Delegate router (X-D8): is a user request heavy enough to offer Claude Code?

Tier L only (ADR-008 D1): a deterministic pre-filter decides the obvious cases; the local model is asked only when the
rules are unsure, and its answer must be valid JSON with enough confidence. The router never starts a job by itself
unless the user switched on `delegate.auto.<category>`; otherwise it returns a suggestion for chat to show."""
import json
import logging
import re

log = logging.getLogger("kai.delegate_router")

CATEGORIES = ("code", "analysis", "research")
MIN_CONF = 0.6
SETTING_ON, AUTO_PREFIX = "delegate.router", "delegate.auto."
EST_USD = {"code": 1.0, "analysis": 0.6, "research": 0.8}  # rough per-job estimates; the real cap is delegate.budget_usd

_SCOPE = r"(whole|entire|across|all (the )?(files|modules|services|tests)|repo(sitory)?|codebase|every)"
_CODE = re.compile(rf"\b(refactor|migrate|rewrite|implement|port|rename|upgrade)\b.*\b{_SCOPE}|\b{_SCOPE}\b.*\b(refactor|migrate|rewrite|implement)\b", re.I | re.S)
_ANALYSIS = re.compile(r"\b(audit|review|analy[sz]e)\b.*\b(repo|codebase|all|entire|whole)\b", re.I | re.S)
_MAYBE = re.compile(r"\b(codebase|repo(sitory)?|source code|across (the )?services|go through|investigate|where (do|does|are) we)\b", re.I)

PROMPT = ('Decide if this request needs a long multi-file coding or research session in a code repository. '
          'Reply with JSON only: {{"heavy": true|false, "category": "code|analysis|research", "confidence": 0..1}}.\n\n'
          "Request: {text}")


class Router:
    def __init__(self, store, ask=None):
        self.st, self.ask = store, ask  # ask(kind, prompt) -> str, tier L

    def _rule(self, text: str):
        if _CODE.search(text):
            return "code"
        if _ANALYSIS.search(text):
            return "analysis"
        return None

    def _model(self, text: str):
        if self.ask is None:
            return None
        try:
            raw = self.ask("classify", PROMPT.format(text=text[:1500]))
            m = re.search(r"\{.*\}", raw or "", re.S)
            d = json.loads(m.group(0)) if m else None
        except Exception:  # noqa: BLE001 - a down/garbled local model means "no suggestion", never an error in chat
            log.debug("router classify failed", exc_info=True)
            return None
        if not isinstance(d, dict) or d.get("heavy") is not True or d.get("category") not in CATEGORIES:
            return None
        try:
            return d["category"] if float(d.get("confidence", 0)) >= MIN_CONF else None
        except (TypeError, ValueError):
            return None

    def decide(self, text: str) -> dict:
        none = {"heavy": False, "category": None, "action": "none", "est_usd": 0.0, "message": ""}
        text = (text or "").strip()
        if len(text) < 25 or not self.st.get_setting(SETTING_ON, True):
            return none
        cat = self._rule(text)
        if cat is None and _MAYBE.search(text):
            cat = self._model(text)
        if cat is None:
            return none
        est = EST_USD[cat]
        auto = bool(self.st.get_setting(AUTO_PREFIX + cat, False))
        return {"heavy": True, "category": cat, "action": "auto" if auto else "suggest", "est_usd": est,
                "message": f"Run this in Claude Code? Estimated cost about ${est:.2f} (read-only plan mode unless you choose otherwise)."}

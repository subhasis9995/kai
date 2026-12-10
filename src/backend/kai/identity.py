"""Agent identity (A-UX1): name, tone, avatar, shown in the UI and added to prompts only when customised.

`terse` (P45-07) is a separate, stronger switch from `tone=concise`: tone is a soft instruction the model may or may
not follow; terse deterministically caveman-compresses the assistant's own reply text before it is saved (see
chat.py's `_final`), so it always takes effect regardless of what the model wrote."""
import re

from .errors import Validation

KEY = "agent.identity"
DEFAULT = {"name": "Kai", "tone": "", "avatar": "🪁", "color": "sky", "terse": False, "answer_view": "smart"}
ANSWER_VIEWS = ("smart", "rules", "off")   # ADR-013: how replies are laid out (smart = rules now + local model upgrade)
COLORS = ("sky", "sand", "lilac", "mint", "rose")
TONES = {"concise": "Keep replies short and to the point.", "warm": "Be warm and friendly.", "formal": "Be formal and precise.",
         "playful": "Be light and a little playful, never at the expense of accuracy."}


def clean(d: dict) -> dict:
    out = {}
    if "name" in d:
        n = re.sub(r"\s+", " ", str(d["name"])).strip()
        if not 1 <= len(n) <= 30 or re.search(r"[<>{}`]", n):
            raise Validation("the name must be 1 to 30 characters", "Avoid < > { } and backticks")
        out["name"] = n
    if "tone" in d:
        t = str(d["tone"]).strip()
        if len(t) > 120 or re.search(r"[{}`]", t):
            raise Validation("the tone must be at most 120 characters")
        out["tone"] = t
    if "avatar" in d:
        a = str(d["avatar"]).strip()
        if not 1 <= len(a) <= 8:
            raise Validation("the avatar must be an emoji or up to 8 characters")
        out["avatar"] = a
    if "color" in d:
        if d["color"] not in COLORS:
            raise Validation(f"colour must be one of {COLORS}")
        out["color"] = d["color"]
    if "terse" in d:
        out["terse"] = bool(d["terse"])
    if "answer_view" in d:
        if d["answer_view"] not in ANSWER_VIEWS:
            raise Validation(f"answer_view must be one of {ANSWER_VIEWS}")
        out["answer_view"] = d["answer_view"]
    return out


class Identity:
    def __init__(self, store, audit=None):
        self.st, self.audit = store, audit

    def get(self) -> dict:
        return {**DEFAULT, **(self.st.get_setting(KEY, {}) or {})}

    def update(self, changes: dict) -> dict:
        new = {**self.get(), **clean(changes)}
        self.st.set_setting(KEY, new)
        if self.audit:
            self.audit.record("user", "identity.update", new["name"][:30])
        return self.get()

    def persona_line(self) -> str:
        """Empty for the default identity so existing prompts are unchanged."""
        i = self.get()
        parts = []
        if i["name"] != DEFAULT["name"]:
            parts.append(f"You are {i['name']}, the user's personal assistant.")
        if i["tone"]:
            parts.append(TONES.get(i["tone"], f"Tone: {i['tone']}.") if i["tone"] in TONES else f"Tone: {i['tone']}.")
        return " ".join(parts)

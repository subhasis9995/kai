"""Starting to pursue a thread (PTR-33): a mandate draft the user edits and confirms, and the "is this done?" confirmation.

Nothing here pursues by itself: `draft` is read-only, `apply` is what the user's confirm button calls. Kai may propose `done`; the user's yes resolves it."""
from __future__ import annotations

import re

from ..errors import Validation
from .store import ThreadStore
from .triage import read_text

_MOVES = {
    "learn": ["Find two or three good sources", "Outline what to cover", "Do the first session"],
    "track": ["Say what on track looks like", "Pick how to measure it", "Do the first small step"],
    "do": ["Do the first step"],
    "decide": ["List the options and what matters", "Compare them", "Recommend one"],
}
DONE_Q = "Is this done?"


def draft(threads: ThreadStore, key) -> dict:
    """What pursuing this would look like, from its own text; the user changes anything before it starts."""
    t = threads.get(key)
    note = threads.note(t["id"])
    read = read_text(f"{t['title']} {note['body']}".strip())
    return {"ref": t["ref_label"], "outcome": t["title"], "why": "", "autonomy": 2, "cadence": "weekly", "due": "",
            "done_when": [{"text": "You say it is done", "kind": "user"}], "first_moves": _MOVES.get(read["intent"], ["Work out the first step"])}


def apply(threads: ThreadStore, key, d: dict, *, session: str = "", origin: str = "button") -> dict:
    """Pursue it with the (edited) draft: outcome, why, autonomy, cadence, done-when, first moves. Returns the mandate."""
    t = threads.get(key)
    outcome = (d.get("outcome") or t["title"]).strip()
    if not outcome:
        raise Validation("say what you want out of this")
    autonomy = int(d.get("autonomy", 2))
    if not 0 <= autonomy <= 4:
        raise Validation("autonomy is 0 to 4")
    if t["stage"] != "pursued":
        threads.transition(t["id"], "pursue", outcome=outcome, session=session, origin=origin)
    fields = {"autonomy": autonomy, "cadence": d.get("cadence") or "weekly"}
    if d.get("why"):
        fields["why"] = d["why"]
    if d.get("due"):
        fields["due"] = d["due"]
    threads.mandate.configure(t["id"], session=session, **fields)
    have = {c["text"] for c in threads.mandate.get(t["id"])["criteria"]}
    for c in d.get("done_when") or []:
        text, kind = (c, "user") if isinstance(c, str) else (c.get("text", ""), c.get("kind", "user"))
        if text.strip() and text.strip() not in have:
            threads.mandate.add_criterion(t["id"], text, kind, session=session)
    have_steps = {s["title"] for s in threads.mandate.get(t["id"])["steps"]}
    for m in d.get("first_moves") or []:
        if m.strip() and m.strip() not in have_steps:
            threads.mandate.add_step(t["id"], m.strip(), origin="kai", session=session)
    return threads.mandate.get(t["id"])


def propose_done(threads: ThreadStore, key, *, session: str = "") -> dict:
    """Kai thinks it is done: one question with a safe default of 'Not yet'. The user's yes (see `answer_ask`) resolves it."""
    t = threads.get(key)
    m = threads.mandate.get(t["id"])
    if m is None:
        raise Validation("only a pursued thread can be proposed as done")
    if next((a for a in m["asks"] if a["state"] == "open" and a["question"].startswith(DONE_Q)), None):
        raise Validation("that question is already waiting for you")
    left = [c["text"] for c in m["criteria"] if not c["met_at"]] if m["criteria"] else []
    q = f"{DONE_Q} {t['title'][:80]}" + (f" Still open: {'; '.join(left[:3])}." if left else "")
    return threads.mandate.ask(t["id"], q, options=["Yes, it is done", "Not yet"], default="Not yet", session=session)


def answer_ask(threads: ThreadStore, key, ask_id: int, answer: str, *, session: str = "") -> dict:
    """Record an answer; a yes to 'Is this done?' resolves the thread (the user's own confirmation overrides unproven evidence, and says so)."""
    t = threads.get(key)
    a = next((x for x in threads.mandate.get(t["id"])["asks"] if x["id"] == int(ask_id)), None)
    out = threads.mandate.answer(t["id"], ask_id, answer, session=session)
    if a and a["question"].startswith(DONE_Q) and re.match(r"(?i)^yes", out["answer"] or ""):
        threads.transition(t["id"], "resolve", resolution="done", override=True, session=session, note="confirmed by you")
    return out

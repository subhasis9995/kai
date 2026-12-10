"""The `thread` chat card (PTR-26, replaces the `goal` card): plain data the UI renders; it never runs anything."""
from __future__ import annotations

from .store import ThreadStore


def thread_card(threads: ThreadStore, t: dict) -> dict:
    card = {"type": "thread", "id": t["id"], "ref": t["ref_label"], "title": t["title"], "stage": t["stage"], "state": t["state"],
            "resolution": t.get("resolution", ""), "health": "", "reason": "", "next": "", "progress": 0.0, "ask": None}
    if t["stage"] == "pursued" and t["state"] == "open":
        m = threads.mandate.get(t["id"])
        if m:
            card["health"], card["reason"] = m["health"]["health"] or "", m["health"].get("reason", "")
            nxt = m.get("next_move")
            card["next"] = nxt["title"] if nxt else ""
            gid = (t.get("facets") or {}).get("goal")
            if gid:
                card["progress"] = threads.goals.get(gid)["progress"]
            ask = next((a for a in m["asks"] if a["state"] == "open"), None)
            if ask:
                card["ask"] = {"id": ask["id"], "question": ask["question"], "options": ask["options"]}
    return card

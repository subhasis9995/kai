"""The one chat command for threads (PTR-23): `/thread`.

    /thread                      the threads that need you first, then the rest of what is open
    /thread <text or link>       keep it as a new thread
    /thread T-12                 open it and make it this chat's focus
    /thread pursue|park|unpark|resolve|reopen|history|export [T-n or title words]
    /thread merge T-3 into T-5

`/note`, `/notes`, `/goal`, `/goals` and `/plan` are gone; natural words ("take a note", "my goal is...") reach the same capability through the catalog.
Everything runs sync (SQL only); callers use `aio.run_blocking`. Returns (reply text, message meta with a `thread` card per thread shown)."""
from __future__ import annotations

import re

from ..errors import AppError, Validation
from .cards import thread_card
from .store import ThreadStore
from .tools import capture_text, describe, find_thread, line

_REF = re.compile(r"^T-\d+$", re.I)
VERBS = ("pursue", "park", "unpark", "resolve", "reopen", "history", "export", "merge", "focus", "leave", "undo")
_RESOLUTIONS = ("done", "kept", "dropped")
USAGE = ("Use /thread <text or link> to keep something, /thread to see your threads, /thread T-12 to open one, or "
         "/thread pursue|park|resolve|reopen|history|export|merge [T-n].")


def _target(threads: ThreadStore, session: str, text: str) -> dict:
    """The named thread, else this chat's primary thread."""
    text = (text or "").strip()
    if text:
        return find_thread(threads, text)
    held = threads.threads_of_session(session) if session else []
    if not held:
        raise Validation("which thread? give its T-number or a few words of its title")
    return held[0]


def listing(threads: ThreadStore, session: str = "") -> tuple[str, dict]:
    rows = threads.list(limit=30)
    if not rows:
        return "No threads yet. Keep something with /thread <text or link>, or just say \"remember ...\".", {}
    need, rest = [], []
    for t in rows:
        h = threads.mandate.health(t["id"]) if t["stage"] == "pursued" and t["state"] == "open" else None
        (need if h and h.get("health") in ("needs_you", "blocked", "locked") else rest).append(t)
    shown = (need + rest)[:12]
    text = f"{len(rows)} thread{'s' if len(rows) != 1 else ''}" + (f", {len(need)} need you" if need else "") + ":\n" + "\n".join("- " + line(threads, t) for t in shown)
    return text, {"cards": [thread_card(threads, t) for t in shown[:6]], "thread_refs": [t["ref_label"] for t in shown[:6]]}


def _focus(threads: ThreadStore, key, session: str) -> None:
    if session:
        threads.focus(key, session)


def is_capture(arg: str) -> bool:
    """True when `/thread <arg>` keeps something new (not a list, a T-number, or a verb)."""
    arg = (arg or "").strip()
    head, _, rest = arg.partition(" ")
    return bool(arg) and not (_REF.match(head) and not rest.strip()) and not (head.lower() in VERBS and (rest.strip() or head.lower() in ("history", "export", "pursue", "park", "unpark", "resolve", "reopen", "leave", "undo")))


def thread_command(threads: ThreadStore, arg: str, *, session: str = "", triager=None) -> tuple[str, dict]:
    arg = (arg or "").strip()
    if not arg:
        return listing(threads, session)
    head, _, rest = arg.partition(" ")
    verb = head.lower()
    try:
        if _REF.match(head) and not rest.strip():
            t = threads.get(head.upper())
            _focus(threads, t["id"], session)
            return describe(threads, t) + "\n\nThis chat is now about it.", {"cards": [thread_card(threads, t)], "thread_refs": [t["ref_label"]]}
        if verb in VERBS and (rest.strip() or verb in ("history", "export", "pursue", "park", "unpark", "resolve", "reopen", "leave")):
            return _verb(threads, verb, rest.strip(), session, triager)
    except AppError as e:
        return f"I could not do that: {e.message}", {}
    reply, meta = capture_text(threads, arg, session=session)
    if meta.get("thread"):
        t = threads.get(meta["thread"])
        meta = meta | {"cards": [thread_card(threads, t)], "thread_refs": [meta["ref"]]}
    return reply, meta


def _verb(threads: ThreadStore, verb: str, rest: str, session: str, triager=None) -> tuple[str, dict]:
    if verb == "merge":
        m = re.match(r"^(.+?)\s+(?:into|to)\s+(.+)$", rest, re.I)
        if not m:
            raise Validation("say it like /thread merge T-3 into T-5")
        a, b = m.group(1), m.group(2)
        src, dst = find_thread(threads, a), find_thread(threads, b)
        threads.merge(src["id"], dst["id"], session=session)
        t = threads.get(dst["id"])
        return f"Merged {src['ref_label']} into {t['ref_label']}.", {"cards": [thread_card(threads, t)], "thread_refs": [t["ref_label"]]}
    if verb == "undo":
        if triager is None:
            raise Validation("undo is not available here")
        t = _target(threads, session, rest)
        return triager.undo(t["id"], session=session), {"thread_refs": [t["ref_label"]]}
    if verb == "leave":
        t = _target(threads, session, rest)
        threads.unbind(t["id"], session)
        return f"This chat is no longer about {t['ref_label']}.", {}
    if verb == "pursue":
        from . import pursue as P  # noqa: PLC0415
        confirmed = rest.lower().endswith(" confirm") or rest.lower() == "confirm"
        key = re.sub(r"\s*confirm$", "", rest, flags=re.I).strip()
        t = _target(threads, session, key)
        if t["stage"] == "pursued":
            return f"{t['ref_label']} is already being pursued.", {"cards": [thread_card(threads, t)], "thread_refs": [t["ref_label"]]}
        d = P.draft(threads, t["id"])
        if confirmed:
            P.apply(threads, t["id"], d, session=session)
            t = threads.get(t["id"])
            return f"I am pursuing {t['ref_label']}: {t['title'][:80]}.", {"cards": [thread_card(threads, t)], "thread_refs": [t["ref_label"]]}
        moves = chr(10).join(f"  {i}. {m}" for i, m in enumerate(d["first_moves"], 1))
        text = (f"Here is how I would pursue {t['ref_label']} {t['title'][:60]}:" + chr(10)
                + f"- Outcome: {d['outcome']}" + chr(10) + f"- Done when: {d['done_when'][0]['text']}" + chr(10)
                + f"- I may research and draft by myself (autonomy {d['autonomy']}), checking in {d['cadence']}" + chr(10)
                + "- First moves:" + chr(10) + moves + chr(10) + chr(10)
                + f"Say **/thread pursue {t['ref_label']} confirm** to start, or change it on the Threads page.")
        return text, {"thread_draft": d, "thread_refs": [t["ref_label"]]}
    words = rest.split()
    resolution = ""
    if verb == "resolve" and words and words[-1].lower() in _RESOLUTIONS:
        resolution, rest = words[-1].lower(), " ".join(words[:-1])
    t = _target(threads, session, rest)
    ref = t["ref_label"]
    if verb == "history":
        ents = threads.entries(t["id"], limit=12)
        body = "\n".join(f"- {e['ts'][:16]} {e['kind']} ({e['author']}): {' '.join((e['text'] or '').split())[:120]}" for e in ents[-12:])
        return f"{ref} {t['title'][:60]} - latest on the timeline:\n{body or '(nothing yet)'}", {"cards": [thread_card(threads, t)], "thread_refs": [ref]}
    if verb == "export":
        out = threads.export(t["id"], "markdown")
        return f"Exported {ref} as {out['filename']}:\n\n{out['content'][:3000]}", {"thread_refs": [ref]}
    if verb == "focus":
        _focus(threads, t["id"], session)
        return f"This chat is now about {ref}.", {"cards": [thread_card(threads, t)], "thread_refs": [ref]}
    action = {"pursue": "pursue", "park": "park", "unpark": "unpark", "reopen": "reopen", "resolve": "resolve"}[verb]
    if verb == "resolve" and not resolution:
        resolution = "done"
    out = threads.transition(t["id"], action, resolution=resolution, session=session, **({"outcome": t["title"]} if action == "pursue" else {}))
    t = threads.get(t["id"])
    say = {"pursue": "I am pursuing", "park": "Parked", "unpark": "Back on", "reopen": "Reopened", "resolve": f"Resolved ({out['resolution']})"}[verb]
    return f"{say} {ref}: {t['title'][:80]}.", {"cards": [thread_card(threads, t)], "thread_refs": [ref]}


def thread_focus_reply(threads: ThreadStore, shape: str, name: str, session: str) -> tuple[str, dict]:
    """The plain-words versions of focus: which threads this chat is on, switch to one, leave it, tie it to another (PTR-25)."""
    try:
        if shape == "thread_focus_list":
            held = threads.threads_of_session(session)
            if not held:
                return "This chat is not on any thread yet. Say what you want to keep, or /thread to see them all.", {}
            return ("This chat is on:\n" + "\n".join(("- (main) " if h["conv_primary"] else "- ") + line(threads, h) for h in held),
                    {"cards": [thread_card(threads, h) for h in held[:4]], "thread_refs": [h["ref_label"] for h in held]})
        if shape == "thread_new":
            threads.clear_primary(session)
            return "Okay, a fresh start. What is it about? Anything you ask for next is kept as a new thread.", {}
        t = find_thread(threads, name)
        if shape == "thread_switch":
            threads.focus(t["id"], session)
            return f"Back on {t['ref_label']}: {t['title'][:80]}.", {"cards": [thread_card(threads, t)], "thread_refs": [t["ref_label"]]}
        held = threads.threads_of_session(session)
        if not held:
            return "There is nothing to add yet; this chat is not on a thread.", {}
        src = held[0]
        if src["id"] == t["id"]:
            return f"This chat is already on {t['ref_label']}.", {}
        threads.link(src["id"], "thread", t["ref_label"], session=session)
        return f"Linked {src['ref_label']} to {t['ref_label']} ({t['title'][:60]}).", {"cards": [thread_card(threads, t)], "thread_refs": [src["ref_label"], t["ref_label"]]}
    except AppError as e:
        return f"I could not do that: {e.message}", {}

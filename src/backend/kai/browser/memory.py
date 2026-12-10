"""Working memory for the browser agent's model (PB-16 / BF-C2).

The default compactor keeps the last 14 history rows and cuts old ones to 220 characters, so a small model forgets what it already
tried (the live run typed the same query four times). This one gives the model:
  1. TRIED SO FAR: one line per action with its outcome, oldest first, repeats collapsed ("x4"). Never cut mid-line.
  2. LATEST: the last three actions with their full observations (pages are what the model needs to choose its next ref).
  3. Any user note or conversation line, whole.
Older observations are reduced to their one-line outcome in (1), so the prompt stays bounded however long the run is."""
import json
from collections import Counter

KEEP_FULL = 3          # newest observations shown whole
OBS_CAP = 3500         # one observation, characters
TRIED_CAP = 45         # lines of "tried so far" shown; the first HEAD_KEEP stay, the middle is summarised by tool counts
HEAD_KEEP = 10
TOTAL_CAP = 12_000
_HIDE_ARGS = {"session_id", "mode"}


def _outcome(result: str) -> str:
    r = (result or "").lstrip()
    low = r.lower()
    if low.startswith("error"):
        return "error: " + r[5:].lstrip(": ")[:70].replace("\n", " ")
    if low.startswith("review_required"):
        return "waiting for approval"
    if low.startswith("the user approved"):
        return "approved, done"
    if low.startswith("the user did not approve"):
        return "NOT approved"
    if low.startswith("denied"):
        return "denied: " + r[6:].lstrip(": ")[:60].replace("\n", " ")
    if low.startswith("uncertain_write"):
        return "uncertain (may have happened)"
    return "ok"


def _label(line: str) -> str:
    head, _, rest = line[len("ACTION "):].partition(" ")
    try:
        args = json.loads(rest) if rest.strip() else {}
    except ValueError:
        args = {}
    bits = ", ".join(f"{k}={str(v)[:40]}" for k, v in (args.items() if isinstance(args, dict) else []) if k not in _HIDE_ARGS)
    return f"{head} {bits}".strip()


def _pairs(history: list[str]) -> list[dict]:
    """ACTION lines with the RESULT line(s) that followed them (a review adds a second RESULT when it is decided)."""
    out: list[dict] = []
    for line in history:
        if line.startswith("ACTION "):
            out.append({"action": line, "label": _label(line), "results": []})
        elif line.startswith("RESULT") and out:
            out[-1]["results"].append(line)
    return out


def _context(history: list[str]) -> list[str]:
    """RESULT lines that come BEFORE any action: what the run was started with (e.g. "Opened session s1: ..." when a browser is
    already open). The model must see them whole."""
    out: list[str] = []
    for line in history:
        if line.startswith("ACTION "):
            break
        if line.startswith("RESULT"):
            out.append(line[:1200])
    return out


def tried_so_far(history: list[str]) -> list[str]:
    """One line per distinct (action, outcome), with a count when it was repeated."""
    seen: dict[str, int] = {}
    order: list[str] = []
    for p in _pairs(history):
        outcome = _outcome(p["results"][-1][len("RESULT"):] if p["results"] else "")
        text = f"{p['label']} -> {outcome}"
        if text not in seen:
            order.append(text)
        seen[text] = seen.get(text, 0) + 1
    return [f"{t} x{seen[t]}" if seen[t] > 1 else t for t in order]


def _pinned(history: list[str]) -> list[str]:
    """AG-1 / PRF-50: the lines before the first action that are not tool results - the loop's pinned lines (persona, date,
    conversation) and the run's start note. They are kept whole however many notes follow."""
    out: list[str] = []
    for line in history:
        if line.startswith("ACTION "):
            break
        if not line.startswith("RESULT"):
            out.append(line)
    return out


def compact_browser(history: list[str], keep_full: int = KEEP_FULL) -> str:
    pairs = _pairs(history)
    pinned = _pinned(history)
    later = history[next((i for i, h in enumerate(history) if h.startswith("ACTION ")), len(history)):]
    notes = [h for h in later if h.startswith(("NOTE", "user:", "assistant:"))]
    context = _context(history)
    if not pairs and not notes and not context and not pinned:
        return ""
    out: list[str] = [n[:1200] for n in pinned] + [n[:1200] for n in notes[-8:]] + context
    if pairs:
        tried = tried_so_far(history)
        out.append("TRIED SO FAR (oldest first):")
        if len(tried) <= TRIED_CAP:
            out += [f"  {i}. {t}" for i, t in enumerate(tried, start=1)]
        else:   # keep how the run started and what it did most recently; count (never silently drop) what happened in between
            tail = tried[-(TRIED_CAP - HEAD_KEEP):]
            middle = tried[HEAD_KEEP:len(tried) - len(tail)]
            kinds = Counter(t.split(" ", 1)[0] for t in middle)
            out += [f"  {i}. {t}" for i, t in enumerate(tried[:HEAD_KEEP], start=1)]
            out.append(f"  ... {len(middle)} more steps in between: " + ", ".join(f"{k} x{n}" for k, n in kinds.most_common(6)))
            out += [f"  {i}. {t}" for i, t in enumerate(tail, start=len(tried) - len(tail) + 1)]
        out.append("LATEST (full detail):")
        for p in pairs[-keep_full:]:
            out.append(p["action"][:400])
            for r in p["results"]:
                out.append(r if len(r) <= OBS_CAP else r[:OBS_CAP] + " …[shortened]")
    text = "\n".join(out)
    return text if len(text) <= TOTAL_CAP else text[:TOTAL_CAP] + "\n…[shortened]"


def compact_tools(tools: list[dict]) -> str:
    """One short line per tool: `- name(required, optional=default?, mode=a|b?) [RISK] first sentence of the description`.
    The default list pastes every tool's whole JSON schema (~6,000 characters for the browser tools), which swamps a 4B model: on a Wikipedia
    article it re-snapshotted 4 times out of 4, and with this list it chose `browser_read` 4 times out of 4. `session_id` is hidden: the agent
    never has to pick it."""
    lines = []
    for t in tools:
        params = t.get("parameters") or {}
        required = set(params.get("required") or [])
        bits = []
        for name, spec in (params.get("properties") or {}).items():
            if name == "session_id":
                continue
            if "enum" in spec:
                shown = f"{name}=" + "|".join(str(v) for v in spec["enum"])
            elif spec.get("default") is not None:
                shown = f"{name}={json.dumps(spec['default'])}"
            else:
                shown = name
            bits.append(shown if name in required else shown + "?")
        first = (t.get("description") or "").split(". ")[0].rstrip(".")[:90]
        lines.append(f"- {t['name']}({', '.join(bits)}) [{t.get('risk', '')}] {first}".rstrip())
    return "\n".join(lines)

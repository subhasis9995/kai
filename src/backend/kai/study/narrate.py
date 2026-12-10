"""Read-aloud instructor (study narration): turn one lesson section's blocks into what a teacher would say.

Text is read as written, with light spoken glue ("Next,", "Here is a key idea"). Diagrams, pictures, charts, tables and code are not
read symbol by symbol: they are explained in plain sentences (what the diagram shows, what leads to what). Pure and deterministic - no
model call, so it is free, instant and testable. Output is a list of short spoken paragraphs; the player reads them one by one."""

import re

MAX_EDGES = 10
MAX_ROWS = 4
MAX_ITEMS = 8
LANG = {
    "python": "Python",
    "py": "Python",
    "javascript": "JavaScript",
    "js": "JavaScript",
    "typescript": "TypeScript",
    "ts": "TypeScript",
    "bash": "shell",
    "sh": "shell",
    "yaml": "YAML",
    "json": "JSON",
    "sql": "SQL",
    "html": "HTML",
    "css": "CSS",
    "java": "Java",
    "go": "Go",
}

_CITE = re.compile(r"\s*\[\d+(?:\s*,\s*\d+)*\]")
_FENCE = re.compile(r"```.*?```", re.S)
_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
_URL = re.compile(r"https?://\S+")
_MD = re.compile(r"[*_`#>~]+")
_BUL = re.compile(r"(?m)^\s*(?:[-*•]|\d+[.)])\s+")
_TABLE_ROW = re.compile(r"(?m)^\s*\|.*\|\s*$")


def clean(text: object) -> str:
    """Markdown / citations / links out; what is left is speakable."""
    t = str(text or "")
    t = _FENCE.sub(" ", t)
    t = _LINK.sub(r"\1", t)
    t = _URL.sub("", t)
    t = re.sub(r"<br\s*/?>", " ", t, flags=re.I)
    t = _CITE.sub("", t)
    t = _TABLE_ROW.sub(" ", t)
    t = _BUL.sub("", t)
    t = _MD.sub("", t)
    return re.sub(r"\s+", " ", t).strip()


def _end(s: str) -> str:
    s = s.strip()
    return s if not s or s[-1] in ".!?:।" else s + "."


def _join(items: list[str]) -> str:
    items = [i for i in items if i]
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


# ---- diagrams ---------------------------------------------------------------------------------------------------

_OPEN = r"(?:\[\[|\[\(|\(\(|\[|\(|\{)"
_CLOSE = r"(?:\]\]|\)\]|\)\)|\]|\)|\})"
_NODE = re.compile(rf"^\s*([A-Za-z_][\w-]*)\s*(?:{_OPEN}\s*\"?(.*?)\"?\s*{_CLOSE})?\s*(?::::\w+)?\s*;?\s*$")
_ARROW = re.compile(r"\s*(?:-->|==>|-\.->|---|--[ox]|-\.-)\s*(?:\|([^|]*)\|)?\s*|\s*--\s+([^-][^>]*?)\s+-->\s*")
_SEQ = re.compile(r"^\s*(\w[\w ]*?)\s*(--?>>?|-[)x]|--[)x])\+?\s*(\w[\w ]*?)\s*:\s*(.+)$")
_PART = re.compile(r"^\s*(?:participant|actor)\s+(\w+)(?:\s+as\s+(.+))?$")
_SKIP = ("subgraph", "end", "classDef", "class ", "style ", "linkStyle", "click ", "direction", "%%", "title", "accTitle", "accDescr")


def _label(s: str) -> str:
    return clean(s).strip('"')


def explain_mermaid(src: str, alt: str = "", caption: str = "") -> list[str]:
    """What a teacher would say about a Mermaid diagram: its subject, then the flow in order, in plain words."""
    src = str(src or "")
    lead = clean(alt or caption)
    intro = f"Let's look at this diagram. {_end(lead)}" if lead else "Let's look at this diagram."
    lines = [ln for ln in (x.strip() for x in src.splitlines()) if ln]
    if not lines:
        return [intro]
    first = lines[0].lower()
    if first.startswith("sequencediagram"):
        return [intro] + _explain_sequence(lines[1:])
    if first.startswith(("flowchart", "graph", "statediagram")):
        return [intro] + _explain_flow(lines[1:])
    labels = [clean(m.group(1)) for m in re.finditer(rf"\w+\s*{_OPEN}\"?([^\]\)\}}\"]+)\"?{_CLOSE}", src)]
    labels = list(dict.fromkeys(x for x in labels if x))[:MAX_ITEMS]
    return [intro + (f" It shows {_join(labels)}." if labels else "")]


def _explain_flow(lines: list[str]) -> list[str]:
    names: dict[str, str] = {}
    edges: list[tuple[str, str, str]] = []

    def name(i: str) -> str:
        return names.get(i) or i.replace("_", " ")

    for ln in lines:
        if ln.startswith(_SKIP):
            continue
        parts = _ARROW.split(ln)
        # re.split with two groups gives [seg, lab1, lab2, seg, lab1, lab2, ...]
        segs = parts[0::3]
        labs = [(parts[i + 1] or parts[i + 2] or "") for i in range(0, len(parts) - 1, 3)]
        ids: list[str] = []
        for seg in segs:
            m = _NODE.match(seg)
            if not m or m.group(1) in ("[*]",):
                ids.append("")
                continue
            i, lab = m.group(1), m.group(2)
            if lab and _label(lab):
                names[i] = _label(lab)
            ids.append(i)
        for k, lab in enumerate(labs):
            if k + 1 < len(ids) and ids[k] and ids[k + 1]:
                edges.append((ids[k], ids[k + 1], _label(lab)))
    if not edges:
        shown = list(dict.fromkeys(names.values()))[:MAX_ITEMS]
        return [f"It shows {_join(shown)}."] if shown else []
    out: list[str] = []
    targets = {b for _, b, _ in edges}
    start = [a for a, _, _ in edges if a not in targets]
    if start:
        out.append(f"It starts at {name(start[0])}.")
    by_src: dict[str, list[tuple[str, str]]] = {}
    for a, b, lab in edges:
        by_src.setdefault(a, []).append((b, lab))
    said = 0
    for a, outs in by_src.items():
        if said >= MAX_EDGES:
            out.append("There are a few more connections, which you can follow on the picture.")
            break
        if len(outs) == 1:
            b, lab = outs[0]
            out.append(f"{name(a)} {'sends ' + lab + ' to' if lab else 'leads to'} {name(b)}.")
        else:
            out.append(f"From {name(a)}, it can go to {_join([name(b) + (' when ' + lab if lab else '') for b, lab in outs])}.")
        said += len(outs)
    return out


def _explain_sequence(lines: list[str]) -> list[str]:
    who: dict[str, str] = {}
    msgs: list[tuple[str, str, str, str]] = []
    for ln in lines:
        p = _PART.match(ln)
        if p:
            who[p.group(1)] = _label(p.group(2) or p.group(1))
            continue
        m = _SEQ.match(ln)
        if m:
            msgs.append((m.group(1).strip(), m.group(3).strip(), m.group(2), _label(m.group(4))))
    if not msgs:
        return []
    names = list(dict.fromkeys([m[0] for m in msgs] + [m[1] for m in msgs]))
    nm = lambda i: who.get(i, i)  # noqa: E731
    out = [f"The people and systems involved are {_join([nm(n) for n in names][:MAX_ITEMS])}."]
    opener = ["First", "Then", "After that", "Next", "Following that", "Then"]
    for k, (a, b, arrow, text) in enumerate(msgs[:MAX_EDGES]):
        lead = "Finally" if k == len(msgs[:MAX_EDGES]) - 1 and k > 0 and len(msgs) <= MAX_EDGES else opener[k % len(opener)] if k else "First"
        verb = f"{nm(a)} answers {nm(b)}" if arrow.startswith("--") else f"{nm(a)} tells {nm(b)}"
        out.append(f"{lead}, {verb}: {text}.")
    if len(msgs) > MAX_EDGES:
        out.append("The exchange carries on a little further on the picture.")
    return out


# ---- blocks -----------------------------------------------------------------------------------------------------


def _items(items: list, key: str = "text") -> list[str]:
    out = []
    for it in items[:MAX_ITEMS]:
        v = it.get(key) if isinstance(it, dict) else it
        v = clean(v)
        if v:
            out.append(v)
    return out


def narrate_block(b: dict) -> list[str]:
    t = b.get("type")
    if t == "headline":
        return [_end(clean(b.get("text")) + (f" {clean(b.get('value'))} {clean(b.get('unit'))}".rstrip() if b.get("value") else ""))]
    if t == "markdown":
        return [_end(clean(c)) for c in re.split(r"\n\s*\n", str(b.get("text") or "")) if clean(c)]
    if t == "prose":
        out = []
        for s in b.get("sections") or []:
            h, x = clean(s.get("heading")), clean(s.get("text"))
            if h:
                out.append(_end(h))
            if x:
                out.append(_end(x))
        return out
    if t == "keypoints":
        pts = _items(b.get("items") or [])
        return (
            ["Here are the key points to remember."]
            + [f"{['First', 'Second', 'Third', 'Fourth', 'Fifth', 'Sixth', 'Seventh', 'Eighth'][i]}, {_end(p[0].lower() + p[1:])}" for i, p in enumerate(pts)]
            if pts
            else []
        )
    if t == "steps":
        its = [it for it in (b.get("items") or [])[:MAX_ITEMS] if isinstance(it, dict)]
        out = ["Let's go through the steps in order."]
        for i, it in enumerate(its, 1):
            out.append(_end(f"Step {i}: {clean(it.get('title'))}. {clean(it.get('detail'))}".replace(". .", ".")))
        return out if its else []
    if t == "callout":
        lead = {
            "tip": "Here is a useful tip.",
            "warn": "Be careful here.",
            "error": "Watch out, this is a common mistake.",
            "info": "Here is an important note.",
        }.get(str(b.get("tone")), "Here is an important note.")
        return [lead, _end(clean(b.get("text")))] if clean(b.get("text")) else []
    if t == "quote":
        return [_end(f"As {clean(b.get('who'))} puts it: {clean(b.get('text'))}" if b.get("who") else f"Here is a quote: {clean(b.get('text'))}")]
    if t == "table":
        cols = [clean(c) for c in b.get("columns") or []]
        rows = b.get("rows") or []
        out = [f"This table compares {_join(cols)}." if cols else "Here is a table."]
        for r in rows[:MAX_ROWS]:
            cells = [clean(c) for c in r]
            out.append(_end("; ".join(f"{c}: {v}" for c, v in zip(cols, cells, strict=False) if v) if cols else ", ".join(cells)))
        if len(rows) > MAX_ROWS:
            extra = len(rows) - MAX_ROWS
            out.append(f"There {'is 1 more row' if extra == 1 else f'are {extra} more rows'} in the table, on the screen.")
        return out
    if t == "chart":
        labels = [clean(x) for x in b.get("labels") or []]
        out = [f"This is a {b.get('kind', 'bar')} chart. {_end(clean(b.get('caption')))}".strip()]
        for s in (b.get("series") or [])[:2]:
            vals = list(zip(labels, s.get("values") or [], strict=False))
            if vals:
                hi = max(vals, key=lambda p: p[1])
                lo = min(vals, key=lambda p: p[1])
                out.append(f"For {clean(s.get('name'))}, the highest is {hi[0]} at {hi[1]}, and the lowest is {lo[0]} at {lo[1]}.")
        return out
    if t == "stats":
        its = [f"{clean(i.get('label'))} is {clean(i.get('value'))}" for i in (b.get("items") or [])[:MAX_ITEMS] if isinstance(i, dict)]
        return [_end("Some numbers worth knowing. " + _join(its))] if its else []
    if t == "compare":
        out = ["Let's compare the options."]
        for o in (b.get("options") or [])[:4]:
            pros, cons = _join(_items(o.get("pros") or [], "")), _join(_items(o.get("cons") or [], ""))
            out.append(_end(f"{clean(o.get('name'))}: " + (f"good because {pros}. " if pros else "") + (f"The downside is {cons}." if cons else "")))
        return out
    if t in ("list", "timeline", "checklist"):
        key = "title" if t != "checklist" else "text"
        its = _items(b.get("items") or [], key)
        if t == "timeline":
            its = [f"{clean(i.get('date'))}, {clean(i.get('title'))}" for i in (b.get("items") or [])[:MAX_ITEMS] if isinstance(i, dict)]
        return [("Here is the timeline. " if t == "timeline" else "Here is the list. ") + _end(_join(its))] if its else []
    if t == "code":
        lang = LANG.get(clean(b.get("lang")).lower(), clean(b.get("lang"))) or "code"
        n = len([ln for ln in str(b.get("text") or "").splitlines() if ln.strip()])
        out = [f"Here is a {lang} example of about {n} lines. I will not read the code out loud, so please read it on the screen."]
        if b.get("output"):
            out.append("When it runs, it prints a result, shown below the code.")
        return out
    if t == "math":
        return ["There is a formula here. Take a moment to read it on the screen."]
    if t == "image":
        d = clean(b.get("alt") or b.get("caption"))
        return [_end(f"This picture shows {d}")] if d else ["There is a picture here."]
    if t == "diagram":
        return explain_mermaid(b.get("mermaid", ""), b.get("alt", ""), b.get("caption", ""))
    if t == "svgdiagram":
        nodes = {n.get("id"): clean(n.get("label")) for n in b.get("nodes") or [] if isinstance(n, dict)}
        edges = [(nodes.get(e.get("from"), ""), nodes.get(e.get("to"), ""), clean(e.get("label"))) for e in b.get("edges") or [] if isinstance(e, dict)]
        lead = clean(b.get("alt") or b.get("caption"))
        out = [f"Let's look at this diagram. {_end(lead)}".strip()]
        out += [_end(f"{a} {'sends ' + lab + ' to' if lab else 'leads to'} {c}") for a, c, lab in edges[:MAX_EDGES] if a and c]
        return out
    if t == "exercise":
        out = ["Now it is your turn. Try this exercise."]
        if clean(b.get("prompt")):
            out.append(_end(clean(b.get("prompt"))))
        if b.get("hint"):
            out.append("There is a hint on the screen if you get stuck.")
        return out
    return []  # followups, actions, choices, place, anything new: buttons and links are not read


def narrate_section(title: str, blocks: list[dict], *, first: bool = False) -> dict:
    """{"title", "chunks": [spoken paragraph, ...], "text": all chunks joined}. The section title opens it like a teacher would."""
    chunks = [(f"Let's begin with {clean(title)}." if first else f"Now, {clean(title)}.")] if clean(title) else []
    for b in blocks or []:
        if isinstance(b, dict):
            chunks.extend(c.strip() for c in narrate_block(b) if c and c.strip())
    return {"title": clean(title), "chunks": chunks, "text": " ".join(chunks)}

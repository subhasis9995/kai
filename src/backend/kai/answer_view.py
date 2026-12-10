"""Answer view catalog (ADR-013, SPEC-answerview AV-2): the only block types an assistant reply may be drawn with.

A view is plain data: `{"v": 1, "by": "rules"|"local", "shape": ..., "blocks": [...]}`. Nothing in it is executed.
`validate_view` coerces and caps every block; a block that cannot be repaired is dropped, never the whole view.
The TS union `AnswerBlock` (ui/src/features/chat/answer/types.ts) and the renderer must list the same types
(guarded by tests/test_answer_view.py)."""
from __future__ import annotations

import re
from urllib.parse import quote_plus

VERSION = 1
SHAPES = ("plain", "prose", "structured", "mixed", "status")
BLOCK_TYPES = ("headline", "keypoints", "table", "chart", "stats", "steps", "compare", "list", "callout", "code",
               "markdown", "followups", "prose", "timeline", "checklist", "quote", "image", "place", "math", "diagram",
               "actions", "choices", "exercise", "svgdiagram")
ICONS = ("train", "clock", "money", "calendar", "place", "warn", "check", "info", "star", "link")
TONES = ("good", "bad", "warn", "neutral")
MAX_BLOCKS = 24
MAX_TEXT = 4000
MAX_ROWS = 60

_SAFE_URL = re.compile(r"^(https?://[^\s<>\"']+|/api/[\w\-./?=&%]+)$", re.I)
_APP_PATH = re.compile(r"^/(app/)?[\w\-/]*$")


def _s(v, cap: int = MAX_TEXT) -> str:
    if v is None:
        return ""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        v = format(v, "g")
    return str(v).strip()[:cap]


def _num(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return v
    try:
        return float(str(v).replace(",", "").strip())
    except ValueError:
        return None


def _strs(v, lo: int = 0, hi: int = 50, cap: int = 600) -> list[str] | None:
    if not isinstance(v, list):
        return None
    out = [s for s in (_s(x, cap) for x in v) if s][:hi]
    return out if len(out) >= lo else None


def _cite(v) -> list[int]:
    if isinstance(v, int) and not isinstance(v, bool):
        v = [v]
    return [int(x) for x in v if isinstance(x, int) and not isinstance(x, bool) and 0 < x < 100][:6] if isinstance(v, list) else []


def _url(v) -> str:
    u = _s(v, 2000)
    return u if _SAFE_URL.match(u) else ""


def _items(v, lo: int, hi: int, fn) -> list | None:
    if not isinstance(v, list):
        return None
    out = [x for x in (fn(i) for i in v[:hi * 2] if isinstance(i, (dict, str))) if x][:hi]
    return out if len(out) >= lo else None


def _opt(d: dict, **kv) -> dict:
    """Keep only keys whose value is set (keeps blocks small and the TS side free of nulls)."""
    d.update({k: v for k, v in kv.items() if v not in (None, "", [], {})})
    return d


def _text_item(i, cap=600):
    if isinstance(i, str):
        i = {"text": i}
    t = _s(i.get("text"), cap)
    return _opt({"text": t}, icon=i.get("icon") if i.get("icon") in ICONS else None, cite=_cite(i.get("cite"))) if t else None


def _b_headline(b):
    t = _s(b.get("text"), 400)
    return _opt({"text": t}, value=_s(b.get("value"), 60), unit=_s(b.get("unit"), 20), as_of=_s(b.get("as_of"), 40),
                cite=_cite(b.get("cite"))) if t else None


def _b_keypoints(b):
    items = _items(b.get("items"), 1, 12, _text_item)
    return {"items": items} if items else None


def _b_table(b):
    cols = _strs(b.get("columns"), 1, 12, 80)
    rows = b.get("rows")
    if not cols or not isinstance(rows, list):
        return None
    n = len(cols)
    out = []
    for r in rows[:MAX_ROWS]:
        if isinstance(r, list):
            cells = [_s(c, 300) for c in r[:n]]
            out.append(cells + [""] * (n - len(cells)))
    if not out:
        return None
    hl = b.get("highlight_col")
    return _opt({"columns": cols, "rows": out}, caption=_s(b.get("caption"), 400),
                highlight_col=hl if isinstance(hl, int) and not isinstance(hl, bool) and 0 <= hl < n else None)


def _b_chart(b):
    kind = b.get("kind") if b.get("kind") in ("bar", "line", "donut") else "bar"
    labels = _strs(b.get("labels"), 3, 40, 60)
    if not labels:
        return None
    series = []
    for s in (b.get("series") or [])[:4]:
        if not isinstance(s, dict):
            continue
        vals = [_num(x) for x in (s.get("values") or [])][:len(labels)]
        if len(vals) == len(labels) and all(v is not None for v in vals):
            series.append({"name": _s(s.get("name"), 60) or "value", "values": vals})
    if not series:
        return None
    if kind == "donut":
        series = series[:1]
        if any(v < 0 for v in series[0]["values"]):
            return None
    return _opt({"kind": kind, "labels": labels, "series": series}, unit=_s(b.get("unit"), 20), caption=_s(b.get("caption"), 400))


def _b_stats(b):
    def one(i):
        if not isinstance(i, dict):
            return None
        lab, val = _s(i.get("label"), 60), _s(i.get("value"), 40)
        return _opt({"label": lab, "value": val}, delta=_s(i.get("delta"), 30),
                    tone=i.get("tone") if i.get("tone") in TONES else None) if lab and val else None
    items = _items(b.get("items"), 1, 6, one)
    return {"items": items} if items else None


def _titled(i, detail="detail"):
    if isinstance(i, str):
        i = {"title": i}
    t = _s(i.get("title"), 300)
    return _opt({"title": t}, **{detail: _s(i.get(detail), 1500)}) if t else None


def _b_steps(b):
    items = _items(b.get("items"), 1, 20, _titled)
    return {"items": items} if items else None


def _b_compare(b):
    def one(o):
        if not isinstance(o, dict) or not _s(o.get("name")):
            return None
        return _opt({"name": _s(o.get("name"), 80), "pros": _strs(o.get("pros"), 0, 8, 300) or [],
                     "cons": _strs(o.get("cons"), 0, 8, 300) or []}, verdict=_s(o.get("verdict"), 300))
    opts = _items(b.get("options"), 2, 4, one)
    return {"options": opts} if opts else None


def _b_list(b):
    def one(i):
        if isinstance(i, str):
            i = {"title": i}
        t = _s(i.get("title"), 200)
        if not t:
            return None
        opn = _s(i.get("open"), 200)
        return _opt({"title": t}, subtitle=_s(i.get("subtitle"), 400), meta=_s(i.get("meta"), 120), url=_url(i.get("url")),
                    open=opn if _APP_PATH.match(opn) else None, badge=_s(i.get("badge"), 30),
                    tone=i.get("tone") if i.get("tone") in TONES else None, cite=_cite(i.get("cite")))
    items = _items(b.get("items"), 1, 30, one)
    return {"items": items} if items else None


def _b_callout(b):
    t = _s(b.get("text"), 1500)
    return {"tone": b.get("tone") if b.get("tone") in ("info", "warn", "tip", "error") else "info", "text": t} if t else None


def _b_code(b):
    t = str(b.get("text") or "")[:20000]
    checked = b.get("checked") if b.get("checked") in ("ran", "not_run", "failed") else None    # study lessons: was the sample really run (ST-7)
    return _opt({"lang": _s(b.get("lang"), 20), "text": t}, filename=_s(b.get("filename"), 120), output=str(b.get("output") or "")[:4000].strip(),
                checked=checked, **({"sdk": True} if b.get("sdk") is True else {})) if t.strip() else None


def _b_markdown(b):
    t = str(b.get("text") or "").strip()[:20000]
    return {"text": t} if t else None


def _b_followups(b):
    items = _strs(b.get("items"), 1, 3, 160)
    return {"items": items} if items else None


def _b_prose(b):
    def one(s):
        if isinstance(s, str):
            s = {"text": s}
        t = str(s.get("text") or "").strip()[:20000]
        return _opt({"text": t}, heading=_s(s.get("heading"), 200)) if t else None
    secs = _items(b.get("sections"), 1, 40, one)
    return _opt({"sections": secs}, title=_s(b.get("title"), 200)) if secs else None


def _b_timeline(b):
    def one(i):
        if not isinstance(i, dict):
            return None
        d, t = _s(i.get("date"), 40), _s(i.get("title"), 300)
        return _opt({"date": d, "title": t}, detail=_s(i.get("detail"), 1000), cite=_cite(i.get("cite"))) if d and t else None
    items = _items(b.get("items"), 1, 30, one)
    return {"items": items} if items else None


def _b_checklist(b):
    def one(i):
        if isinstance(i, str):
            i = {"text": i}
        t = _s(i.get("text"), 300)
        return _opt({"text": t}, done=True if i.get("done") is True else None) if t else None
    items = _items(b.get("items"), 1, 40, one)
    return {"items": items} if items else None


def _b_quote(b):
    t = _s(b.get("text"), 1500)
    return _opt({"text": t}, who=_s(b.get("who"), 120), cite=_cite(b.get("cite"))) if t else None


def _b_image(b):
    src = _url(b.get("src"))
    return _opt({"src": src, "alt": _s(b.get("alt"), 200) or "image"}, caption=_s(b.get("caption"), 300), credit=_s(b.get("credit"), 200)) if src else None


def _b_place(b):
    name = _s(b.get("name"), 200)
    url = _url(b.get("maps_url"))
    if not name:
        return None
    if not url:
        url = "https://www.google.com/maps/search/?api=1&query=" + quote_plus(f"{name} {_s(b.get('address'), 300)}".strip())
    return _opt({"name": name, "maps_url": url}, address=_s(b.get("address"), 300))


def _b_math(b):
    t = _s(b.get("tex"), 4000)
    return {"tex": t} if t else None


def _b_diagram(b):
    t = str(b.get("mermaid") or "").strip()[:8000]
    return _opt({"mermaid": t}, alt=_s(b.get("alt"), 300), caption=_s(b.get("caption"), 300)) if t else None


def _b_svgdiagram(b):
    """A diagram given as data (nodes and edges); the SVG is drawn here by `diagram_svg`, never taken from the model."""
    from .diagram_svg import clean_spec, render_svg  # noqa: PLC0415
    spec = clean_spec(b)
    if spec is None:
        return None
    return _opt({**spec, "svg": render_svg(spec)}, alt=_s(b.get("alt"), 300), caption=_s(b.get("caption"), 300))


def _b_actions(b):
    def one(i):
        if not isinstance(i, dict) or not _s(i.get("label")):
            return None
        send, opn = _s(i.get("send"), 300), _s(i.get("open"), 200)
        if opn and not _APP_PATH.match(opn):
            opn = ""
        return _opt({"label": _s(i.get("label"), 60)}, send=send, open=opn) if (send or opn) else None
    items = _items(b.get("items"), 1, 3, one)
    return {"items": items} if items else None


def _b_choices(b):
    items = _strs(b.get("items"), 2, 6, 120)
    return _opt({"items": items}, question=_s(b.get("question"), 300)) if items else None


def _b_exercise(b):
    """A practice task with a hint and a solution the reader reveals themselves (study lessons, ST-4)."""
    p = _s(b.get("prompt"), 1500)
    return _opt({"prompt": p}, hint=_s(b.get("hint"), 600), solution=_s(b.get("solution"), 3000)) if p else None


_FIX = {t: globals()[f"_b_{t}"] for t in BLOCK_TYPES}


def validate_block(b) -> dict | None:
    """A repaired copy of `b`, or None. Unknown types with text become markdown (ADR-013 D1)."""
    if not isinstance(b, dict):
        return None
    t = b.get("type")
    fix = _FIX.get(t)
    if fix is None:
        txt = b.get("text")
        return {"type": "markdown", "text": _s(txt, 20000)} if isinstance(txt, str) and txt.strip() else None
    try:
        out = fix(b)
    except (TypeError, ValueError, AttributeError):
        return None
    return {"type": t, **out} if out else None


def validate_view(view, by: str = "rules", shape: str = "structured") -> dict | None:
    blocks = view.get("blocks") if isinstance(view, dict) else view
    if not isinstance(blocks, list):
        return None
    out, charts = [], 0
    for b in blocks:
        fixed = validate_block(b)
        if fixed is None:
            continue
        if fixed["type"] == "chart":
            charts += 1
            if charts > 2:
                continue
        out.append(fixed)
        if len(out) >= MAX_BLOCKS:
            break
    if not out:
        return None
    return {"v": VERSION, "by": by, "shape": shape if shape in SHAPES else "structured", "blocks": out}

"""Structured diagram -> safe, themed SVG (answer block `svgdiagram`).

The model supplies only data: `{"nodes": [{id, label, sub?, focal?}], "edges": [{from, to, label?}]}`. Layout and drawing are plain code, so the
output is deterministic and can contain only the fixed tag set below; every piece of text is escaped. Colours are the app's own CSS variables
(`--color-fg`, `--color-panel`, ...), so it follows light/dark themes.

Style rules keep diagrams readable: a small box and arrow budget, at most two accent (focal) boxes, orthogonal connectors only, short upper-case arrow labels on an opaque mask,
no shadows, small corner radius."""
from __future__ import annotations

import re
from html import escape

MAX_NODES, MAX_EDGES, MAX_FOCAL = 12, 16, 2
LABEL_MAX, SUB_MAX, ARROW_MAX = 40, 40, 14
_ID = re.compile(r"[^A-Za-z0-9_-]")
H, SUB_H, GAP_X, GAP_Y, PAD = 48, 62, 116, 34, 26
RADIUS = 9
CHAR_W = 7.4


def _t(v, cap: int) -> str:
    return " ".join(str(v if v is not None else "").split())[:cap]


def clean_spec(raw) -> dict | None:
    """Coerce model output to a drawable spec, or None (fewer than two boxes). Duplicate ids, unknown ends and self-loops are dropped."""
    if not isinstance(raw, dict) or not isinstance(raw.get("nodes"), list):
        return None
    nodes, seen, focal = [], set(), 0
    for n in raw["nodes"]:
        if not isinstance(n, dict) or len(nodes) >= MAX_NODES:
            continue
        nid, label = _ID.sub("", _t(n.get("id"), 30)), _t(n.get("label"), LABEL_MAX)
        if not nid or not label or nid in seen:
            continue
        seen.add(nid)
        item = {"id": nid, "label": label}
        if sub := _t(n.get("sub"), SUB_MAX):
            item["sub"] = sub
        if n.get("focal") is True and focal < MAX_FOCAL:
            item["focal"] = True
            focal += 1
        nodes.append(item)
    if len(nodes) < 2:
        return None
    edges, pairs = [], set()
    for e in raw.get("edges") if isinstance(raw.get("edges"), list) else []:
        if not isinstance(e, dict) or len(edges) >= MAX_EDGES:
            continue
        a, b = _ID.sub("", _t(e.get("from"), 30)), _ID.sub("", _t(e.get("to"), 30))
        if a not in seen or b not in seen or a == b or (a, b) in pairs:
            continue
        pairs.add((a, b))
        item = {"from": a, "to": b}
        if lab := _t(e.get("label"), ARROW_MAX):
            item["label"] = lab
        edges.append(item)
    return {"nodes": nodes, "edges": edges}


def _ranks(spec: dict) -> dict[str, int]:
    """Longest-path rank on the graph with back edges (found by DFS) ignored, so cycles never loop forever."""
    out: dict[str, list[str]] = {n["id"]: [] for n in spec["nodes"]}
    for e in spec["edges"]:
        out[e["from"]].append(e["to"])
    state: dict[str, int] = {}
    fwd: list[tuple[str, str]] = []

    def dfs(u: str):
        state[u] = 1
        for v in out[u]:
            if state.get(v) == 1:
                continue                      # back edge
            fwd.append((u, v))
            if v not in state:
                dfs(v)
        state[u] = 2

    for n in spec["nodes"]:
        if n["id"] not in state:
            dfs(n["id"])
    rank = {n["id"]: 0 for n in spec["nodes"]}
    for _ in range(len(rank)):
        for u, v in fwd:
            if rank[v] < rank[u] + 1:
                rank[v] = rank[u] + 1
    return rank


def _width(n: dict) -> float:
    return max(112.0, round(max(len(n["label"]) * CHAR_W, len(n.get("sub", "")) * 6.2) + 32, 1))


def _rounded(pts: list[tuple[float, float]], r: float = RADIUS) -> str:
    """Axis-aligned polyline with softly rounded elbows (each corner is a quadratic curve through the corner point)."""
    pts = [p for i, p in enumerate(pts) if i == 0 or p != pts[i - 1]]
    d = [f"M{pts[0][0]} {pts[0][1]}"]
    for a, p, b in zip(pts, pts[1:], pts[2:], strict=False):
        la, lb = abs(p[0] - a[0]) + abs(p[1] - a[1]), abs(b[0] - p[0]) + abs(b[1] - p[1])
        k = min(r, la / 2, lb / 2)
        s1 = (round(p[0] + (a[0] - p[0]) / la * k, 1), round(p[1] + (a[1] - p[1]) / la * k, 1))
        s2 = (round(p[0] + (b[0] - p[0]) / lb * k, 1), round(p[1] + (b[1] - p[1]) / lb * k, 1))
        d.append(f"L{s1[0]} {s1[1]} Q{p[0]} {p[1]} {s2[0]} {s2[1]}")
    d.append(f"L{pts[-1][0]} {pts[-1][1]}")
    return " ".join(d)


def render_svg(spec: dict) -> str:
    rank = _ranks(spec)
    cols: dict[int, list[dict]] = {}
    for n in spec["nodes"]:
        cols.setdefault(rank[n["id"]], []).append(n)
    col_w = {r: max(_width(n) for n in ns) for r, ns in cols.items()}
    col_h = {r: sum(SUB_H if n.get("sub") else H for n in ns) + GAP_Y * (len(ns) - 1) for r, ns in cols.items()}
    tallest = max(col_h.values())
    pos: dict[str, tuple[float, float, float, float]] = {}      # id -> x, y, w, h
    x = float(PAD)
    for r in sorted(cols):
        y = PAD + (tallest - col_h[r]) / 2
        for n in cols[r]:
            h = SUB_H if n.get("sub") else H
            pos[n["id"]] = (x, y, col_w[r], h)
            y += h + GAP_Y
        x += col_w[r] + GAP_X
    width, back_room = x - GAP_X + PAD, 40 if any(rank[e["to"]] <= rank[e["from"]] for e in spec["edges"]) else 0
    height = PAD * 2 + tallest + back_room

    # fan out connectors that share a box side so they never overlap
    out_n: dict[str, int] = {}
    in_n: dict[str, int] = {}
    for e in spec["edges"]:
        out_n[e["from"]] = out_n.get(e["from"], 0) + 1
        in_n[e["to"]] = in_n.get(e["to"], 0) + 1
    out_i: dict[str, int] = {}
    in_i: dict[str, int] = {}

    def port(nid: str, k: int, total: int) -> float:
        _, y, _, h = pos[nid]
        return round(y + h * (k + 1) / (total + 1), 1)

    paths, labels = [], []
    for e in spec["edges"]:
        a, b = e["from"], e["to"]
        ax, ay, aw, ah = pos[a]
        bx, by, bw, bh = pos[b]
        ka, kb = out_i.get(a, 0), in_i.get(b, 0)
        out_i[a], in_i[b] = ka + 1, kb + 1
        if rank[b] <= rank[a]:                              # a return or same-column edge goes under the boxes
            lane = round(PAD + tallest + 16 + 7 * ka, 1)
            # leave by the source's left side into the clear gap, never down through the boxes stacked below it
            sy, sx, tx = port(a, ka, out_n[a]), round(ax - 20, 1), round(bx + bw * (kb + 1) / (in_n[b] + 1), 1)
            pts = [(round(ax, 1), sy), (sx, sy), (sx, lane), (tx, lane), (tx, round(by + bh + 3, 1))]
            lab_xy = ((sx + tx) / 2, lane)
        else:
            sy, ty = port(a, ka, out_n[a]), port(b, kb, in_n[b])
            sx, tx = round(ax + aw, 1), round(bx - 2, 1)
            if sy == ty:
                pts, lab_xy = [(sx, sy), (tx, sy)], ((sx + tx) / 2, sy)
            else:
                xm = round(sx + 24 + 8 * ka, 1) if rank[b] - rank[a] == 1 else round(sx + 24, 1)
                pts, lab_xy = [(sx, sy), (xm, sy), (xm, ty), (tx, ty)], (xm, (sy + ty) / 2)
            if rank[b] - rank[a] > 1:                         # skips a column: hop over the boxes in between by going under them
                lane = round(PAD + tallest + 16 + 7 * ka, 1)
                ex = round(tx - 40 - 7 * kb, 1)                           # clear of the return edges' lane
                pts = [(sx, sy), (round(sx + 14, 1), sy), (round(sx + 14, 1), lane), (ex, lane), (ex, ty), (tx, ty)]
                lab_xy = ((sx + tx) / 2, lane)
        paths.append(f'<path class="edge" d="{_rounded(pts)}" fill="none" stroke-linejoin="round" marker-end="url(#kd-arrow)"/>')
        if e.get("label"):
            t = escape(e["label"].upper(), quote=True)
            w = round(len(t) * 5.6 + 8, 1)
            lx, ly = round(lab_xy[0], 1), round(lab_xy[1], 1)
            vertical = rank[b] > rank[a] and port(a, ka, out_n[a]) != port(b, kb, in_n[b])
            if vertical:                                      # beside the vertical run, never on top of it
                labels.append(f'<rect x="{round(lx + 6, 1)}" y="{round(ly - 7, 1)}" width="{w}" height="14" rx="3" style="fill:var(--color-panel,#fff)"/>'
                              f'<text x="{round(lx + 10, 1)}" y="{round(ly + 3, 1)}" class="lab">{t}</text>')
            else:
                labels.append(f'<rect x="{round(lx - w / 2, 1)}" y="{round(ly - 7, 1)}" width="{w}" height="14" rx="3" style="fill:var(--color-panel,#fff)"/>'
                              f'<text x="{round(lx - w / 2 + 4, 1)}" y="{round(ly + 3, 1)}" class="lab">{t}</text>')

    boxes = []
    for n in spec["nodes"]:
        x0, y0, w, h = pos[n["id"]]
        if n.get("focal"):
            style = "fill:color-mix(in srgb,var(--color-accent,#bf4520) 9%,var(--color-panel,#fff));stroke:color-mix(in srgb,var(--color-accent,#bf4520) 70%,var(--color-panel,#fff))"
        else:
            style = "fill:color-mix(in srgb,var(--color-fg,#2d3142) 3%,var(--color-panel,#fff));stroke:color-mix(in srgb,var(--color-fg,#2d3142) 38%,var(--color-panel,#fff))"
        cy = y0 + (h / 2 + 5 if not n.get("sub") else 26)
        text = f'<text x="{round(x0 + w / 2, 1)}" y="{round(cy, 1)}" text-anchor="middle" class="node">{escape(n["label"], quote=True)}</text>'
        if n.get("sub"):
            text += f'<text x="{round(x0 + w / 2, 1)}" y="{round(y0 + 45, 1)}" text-anchor="middle" class="sub">{escape(n["sub"], quote=True)}</text>'
        tab = (f'<rect x="{round(x0 + 14, 1)}" y="{round(y0 - 0.6, 1)}" width="{round(w - 28, 1)}" height="3" rx="1.5" style="fill:var(--color-accent,#bf4520)"/>'
               if n.get("focal") else "")
        boxes.append(f'<g><rect x="{round(x0, 1)}" y="{round(y0, 1)}" width="{w}" height="{h}" rx="9" style="{style}" stroke-width="1.2"/>{tab}{text}</g>')

    css = ("<style>.edge{stroke:color-mix(in srgb,var(--color-muted,#556274) 85%,var(--color-panel,#fff));stroke-width:1.3}.node{font:600 13.5px system-ui,sans-serif;fill:var(--color-fg,#2d3142)}"
           ".sub{font:400 10.5px ui-monospace,monospace;fill:var(--color-muted,#556274)}"
           ".lab{font:500 8.5px ui-monospace,monospace;letter-spacing:.06em;fill:var(--color-muted,#556274)}</style>")
    w_i, h_i = round(width), round(height)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w_i} {h_i}" width="{w_i}" height="{h_i}" role="img">'
            f'<defs><marker id="kd-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" orient="auto-start-reverse">'
            f'<path d="M1.5 1.5 L8.5 5 L1.5 8.5" fill="none" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5" style="stroke:var(--color-muted,#556274)"/></marker>{css}</defs>'
            f'{"".join(paths)}{"".join(labels)}{"".join(boxes)}</svg>')

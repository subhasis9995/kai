"""Structured diagram -> deterministic, safe SVG (readability rules: few boxes, one accent, orthogonal arrows)."""
import re

from kai import answer_view as AV
from kai.diagram_svg import MAX_EDGES, MAX_NODES, clean_spec, render_svg

SPEC = {
    "nodes": [{"id": "web", "label": "Web app"}, {"id": "api", "label": "API", "sub": "FastAPI", "focal": True}, {"id": "db", "label": "Database"}],
    "edges": [{"from": "web", "to": "api", "label": "https"}, {"from": "api", "to": "db", "label": "sql"}],
}


def test_clean_spec_caps_and_drops_bad_edges():
    spec = clean_spec({"nodes": [{"id": f"n{i}", "label": f"N{i}"} for i in range(30)],
                       "edges": [{"from": "n0", "to": "n1"}, {"from": "n0", "to": "ghost"}, {"from": "n1", "to": "n1"}] + [{"from": "n0", "to": "n2"}] * 40})
    assert len(spec["nodes"]) == MAX_NODES and len(spec["edges"]) <= MAX_EDGES
    assert all(e["to"] != "ghost" and e["from"] != e["to"] for e in spec["edges"])
    assert clean_spec({"nodes": [{"id": "a", "label": "A"}], "edges": []}) is None     # one box is not a diagram
    assert clean_spec("nope") is None


def test_only_two_accents_and_duplicate_ids_dropped():
    spec = clean_spec({"nodes": [{"id": "a", "label": "A", "focal": True}, {"id": "a", "label": "dup"}, {"id": "b", "label": "B", "focal": True},
                                 {"id": "c", "label": "C", "focal": True}], "edges": [{"from": "a", "to": "b"}]})
    assert [n["id"] for n in spec["nodes"]] == ["a", "b", "c"]
    assert sum(1 for n in spec["nodes"] if n.get("focal")) == 2


def test_render_is_deterministic_and_has_every_label():
    a, b = render_svg(clean_spec(SPEC)), render_svg(clean_spec(SPEC))
    assert a == b and a.startswith("<svg") and a.endswith("</svg>")
    for t in ("Web app", "API", "FastAPI", "Database", "HTTPS", "SQL"):
        assert t in a                                       # arrow labels are upper case, short
    assert "var(--color-fg" in a and "filter" not in a      # themed, and no shadows


def test_render_is_hostile_text_safe():
    spec = clean_spec({"nodes": [{"id": "a", "label": "<script>alert(1)</script>"}, {"id": "b", "label": 'x" onload="evil()'}],
                       "edges": [{"from": "a", "to": "b", "label": "<img src=x onerror=1>"}]})
    svg = render_svg(spec)
    assert "<script" not in svg and "<img" not in svg and 'onload="' not in svg    # the quote is escaped, so it cannot start an attribute
    assert not re.search(r"<(?!/?(svg|g|rect|path|text|defs|marker|style)\b)", svg)


def test_cycle_and_isolated_nodes_do_not_crash():
    spec = clean_spec({"nodes": [{"id": "a", "label": "A"}, {"id": "b", "label": "B"}, {"id": "c", "label": "C"}],
                       "edges": [{"from": "a", "to": "b"}, {"from": "b", "to": "a"}]})
    assert "<svg" in render_svg(spec)


def _straight_runs_are_axis_aligned(d: str) -> bool:
    """Walk the path: every `L` run must be horizontal or vertical; `Q` is only an elbow (it ends where the next run starts)."""
    cur = None
    for cmd, nums in re.findall(r"([MLQ])((?:\s*-?\d+(?:\.\d+)?)+)", d):
        n = [float(v) for v in nums.split()]
        end = (n[-2], n[-1])
        if cmd == "L" and cur is not None and abs(cur[0] - end[0]) > 0.01 and abs(cur[1] - end[1]) > 0.01:
            return False
        cur = end
    return True


def test_connectors_are_orthogonal():
    svg = render_svg(clean_spec(SPEC))
    paths = re.findall(r'<path class="edge" d="([^"]+)"', svg)
    assert len(paths) == 2 and all(_straight_runs_are_axis_aligned(d) for d in paths)
    assert not _straight_runs_are_axis_aligned("M0 0 L10 10")            # the check itself rejects a diagonal
    # boxes at different heights are joined by a connector with rounded elbows, not a diagonal
    tall = clean_spec({"nodes": [{"id": "a", "label": "A"}, {"id": "b", "label": "B"}, {"id": "c", "label": "C"}],
                       "edges": [{"from": "a", "to": "b"}, {"from": "a", "to": "c"}]})
    ds = re.findall(r'<path class="edge" d="([^"]+)"', render_svg(tall))
    assert any(" Q" in d for d in ds) and all(_straight_runs_are_axis_aligned(d) for d in ds)


def test_answer_view_block_renders_svg():
    b = AV.validate_block({"type": "svgdiagram", **SPEC, "alt": "web to db", "caption": "flow"})
    assert b["type"] == "svgdiagram" and b["svg"].startswith("<svg") and b["alt"] == "web to db" and len(b["nodes"]) == 3
    assert AV.validate_block({"type": "svgdiagram", "nodes": [{"id": "a", "label": "A"}]}) is None

"""PV-10: answer view catalog validation and the Python/TS/renderer type guard."""
import re
from pathlib import Path

from kai import answer_view as AV

UI = Path(__file__).resolve().parents[1] / "src" / "ui" / "src" / "features" / "chat" / "answer"


def test_unknown_type_with_text_becomes_markdown_else_dropped():
    assert AV.validate_block({"type": "carousel", "text": "hello"}) == {"type": "markdown", "text": "hello"}
    assert AV.validate_block({"type": "carousel", "items": [1]}) is None
    assert AV.validate_block("nope") is None


def test_table_rows_padded_and_capped():
    b = AV.validate_block({"type": "table", "columns": ["a", "b"], "rows": [["1"], ["2", "3", "4"]] + [["x", "y"]] * 100})
    assert b["rows"][0] == ["1", ""] and b["rows"][1] == ["2", "3"] and len(b["rows"]) == AV.MAX_ROWS


def test_chart_needs_three_labels_and_matching_numeric_series():
    assert AV.validate_block({"type": "chart", "labels": ["a", "b"], "series": [{"values": [1, 2]}]}) is None
    assert AV.validate_block({"type": "chart", "labels": ["a", "b", "c"], "series": [{"values": [1, "x", 2]}]}) is None
    b = AV.validate_block({"type": "chart", "kind": "pie", "labels": ["a", "b", "c"], "series": [{"name": "s", "values": ["1,000", 2, 3]}]})
    assert b["kind"] == "bar" and b["series"][0]["values"] == [1000.0, 2, 3]
    assert AV.validate_block({"type": "chart", "kind": "donut", "labels": ["a", "b", "c"], "series": [{"values": [1, -2, 3]}]}) is None


def test_links_are_safe_only():
    b = AV.validate_block({"type": "list", "items": [{"title": "x", "url": "javascript:alert(1)", "open": "https://evil"}]})
    assert b == {"type": "list", "items": [{"title": "x"}]}
    assert AV.validate_block({"type": "image", "src": "data:image/png;base64,xx"}) is None
    a = AV.validate_block({"type": "actions", "items": [{"label": "Go", "open": "/app/goals"}, {"label": "Bad", "open": "http://x"}]})
    assert a == {"type": "actions", "items": [{"label": "Go", "open": "/app/goals"}]}


def test_place_gets_a_maps_link():
    b = AV.validate_block({"type": "place", "name": "Tiger Hill", "address": "Darjeeling"})
    assert b["maps_url"].startswith("https://www.google.com/maps/search/") and "Tiger+Hill" in b["maps_url"]


def test_view_limits():
    v = AV.validate_view([{"type": "markdown", "text": str(i)} for i in range(40)])
    assert len(v["blocks"]) == AV.MAX_BLOCKS and v["v"] == 1 and v["by"] == "rules"
    assert AV.validate_view([]) is None and AV.validate_view({"blocks": "x"}) is None


def test_every_type_has_a_validator_and_ts_type_and_renderer():
    ts = (UI / "types.ts").read_text(encoding="utf-8")
    ts_types = set(re.findall(r"type:\s*'(\w+)'", ts))
    view = (UI / "AnswerView.tsx").read_text(encoding="utf-8")
    rendered = set(re.findall(r"case\s+'(\w+)'", view))
    assert ts_types == set(AV.BLOCK_TYPES), ts_types ^ set(AV.BLOCK_TYPES)
    assert rendered == set(AV.BLOCK_TYPES), rendered ^ set(AV.BLOCK_TYPES)

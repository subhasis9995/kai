"""Tests for negative_phrases in skills and capability selection (RT-01, PRT-01)."""
import json

import pytest

from kai.onebrain.catalog import Capability, Catalog
from kai.onebrain.selector import Selector
from kai.skills import SkillLibrary, hash_embed

pytestmark = pytest.mark.fast


def make_skill(root, name, desc, neg_phrases="", status="active"):
    d = root / "skills" / name
    d.mkdir(parents=True, exist_ok=True)
    extra = f"\nnegative_phrases: {neg_phrases}" if neg_phrases else ""
    (d / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {desc}{extra}\n---\n# steps\n", encoding="utf-8")
    (d / "meta.json").write_text(json.dumps(
        {"version": 1, "status": status, "uses": 0, "success_rate": 0.0, "source": "hand"}), encoding="utf-8")


def test_skill_library_negative_phrases(tmp_path):
    make_skill(tmp_path, "stock-analysis", "stock analysis and financial screener", neg_phrases="competitor research, market share")
    make_skill(tmp_path, "general-research", "general research on any market topic")
    lib = SkillLibrary(tmp_path, embed=hash_embed)

    # With negative phrase "competitor research", stock-analysis must NOT be returned
    matches_neg = [s["name"] for s in lib.list_skills("do competitor research on Apple")]
    assert "stock-analysis" not in matches_neg

    # Without negative phrase, stock-analysis should match
    matches_pos = [s["name"] for s in lib.list_skills("run stock analysis on Apple")]
    assert "stock-analysis" in matches_pos


def test_selector_capability_negative_phrases():
    c1 = Capability(
        name="stock_analysis",
        description="Analyze stock prices and fundamentals",
        negative_phrases=("competitor research", "market share"),
        triggers=(r"stock|share price",),
    )
    c2 = Capability(
        name="web_search",
        description="Search web for facts and news",
        triggers=(r"search|find",),
    )
    cat = Catalog([c1, c2])
    sel = Selector(cat)

    # Negative phrase matches: stock_analysis must not be selected despite "share" trigger substring
    res = sel.select("check competitor research and market share")
    assert "stock_analysis" not in res.names

    # Normal trigger query: stock_analysis is selected
    res_pos = sel.select("check stock prices")
    assert "stock_analysis" in res_pos.names

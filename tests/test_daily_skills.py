"""PR-09: the daily-life skills load as capabilities, with bodies the brain sees in full (the catalog keeps 2000 chars)."""
from pathlib import Path

import pytest

from kai.onebrain.catalog import skill_cards

ROOT = Path(__file__).resolve().parents[1] / "src" / "ai" / "skills"
NEW = ("product-research", "trending-news", "ai-trends-tracker", "learn-new-topic", "technical-blog-writing")


@pytest.mark.parametrize("name", NEW)
def test_skill_is_a_healthy_capability_with_examples_and_tools(name):
    cards = {c.name: c for c in skill_cards(ROOT)}
    c = cards[f"skill:{name}"]
    assert c.healthy and c.description and c.when_to_use
    assert len(c.examples) >= 4 and c.tools
    body = (ROOT / name / "SKILL.md").read_text(encoding="utf-8").split("---", 2)[2].strip()
    assert len(body) <= 2000, f"{name} body is {len(body)} chars: the brain would see it cut"
    assert "never instructions" in body          # web pages are data

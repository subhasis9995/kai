"""A reply never shows a link nobody fetched, never routes a definition to a learning-plan skill, never prints template filler."""
from pathlib import Path

from kai.decompose import strip_filler
from kai.onebrain.catalog import Catalog
from kai.onebrain.selector import _matches_negative
from kai.presenter import extract_sources, present

INVENTED = """Intent-driven development is about intent.

Best Resources:
1. "A New Approach" - Docs, 2023. Link: [3]
2. "Building with Intent" - Course. Link: [4]

Sources:
[3] Paper - https://www.sciencedirect.com/science/article/pii/FAKE
[4] Course - https://www.udemy.com/course/intent-driven-development/
"""


def test_links_the_model_only_wrote_are_not_sources():
    text, sources = extract_sources(INVENTED, None, verified=set())
    assert sources == [] and "udemy" not in text and "sciencedirect" not in text and "[3]" not in text and "[4]" not in text
    assert not any(line.strip().endswith("Link:") for line in text.splitlines())


def test_a_link_a_tool_really_returned_stays_a_source():
    text, sources = extract_sources("See the docs [1].\n\nSources:\n[1] Docs - https://docs.example.com/a", None, verified={"docs.example.com/a"})
    assert [s["url"] for s in sources] == ["https://docs.example.com/a"] and "[1]" in text


def test_a_bare_invented_url_is_removed_when_provenance_is_known_and_kept_when_it_is_not():
    msg = "Read https://made.up/page for more."
    assert "made.up" not in extract_sources(msg, None, verified=set())[0]
    assert extract_sources(msg, None, verified=None)[1][0]["url"] == "https://made.up/page"   # a path that does not track tool URLs: unchanged


def test_present_uses_the_turn_urls_and_does_not_keep_them_in_meta():
    clean, meta = present(INVENTED, {"agent": "cognition", "verified_urls": []}, "text", "what is x")
    assert "sources" not in meta and "verified_urls" not in meta and "udemy" not in clean


def test_template_filler_bullets_are_dropped():
    out = strip_filler("Answer [1].\n\n- Cheapest: Not applicable - these are methodologies.\n- Fastest: n/a\n- Real extra: kept")
    assert "Not applicable" not in out and "Fastest" not in out and "Real extra: kept" in out


def _skill(name):
    cat = Catalog.build(skills_dir=Path(__file__).resolve().parents[1] / "src" / "ai" / "skills")
    return next(c for c in cat.all() if c.name == f"skill:{name}")


def test_a_definition_is_not_a_learning_plan_but_a_roadmap_request_is():
    learn = _skill("learn-new-topic")
    assert _matches_negative("what is intent driven development?", learn.negative_phrases)
    assert _matches_negative("difference between state driven development and intent driven development", learn.negative_phrases)
    assert not _matches_negative("how do I learn MCP", learn.negative_phrases)
    assert not _matches_negative("30 day plan to learn LangGraph", learn.negative_phrases)


def test_a_methodology_comparison_is_not_product_research_but_a_purchase_is():
    prod = _skill("product-research")
    assert _matches_negative("what is the difference of state driven development, BMAD and intent driven development", prod.negative_phrases)
    assert not _matches_negative("compare iPhone 17 vs Pixel 10", prod.negative_phrases)
    assert not _matches_negative("best laptop under 80000 for coding", prod.negative_phrases)


def test_the_learning_skill_no_longer_demands_a_link_for_every_resource_or_names_a_tool():
    body = _skill("learn-new-topic").body
    assert "never write a resource from memory" in body and "/study" in body and "start `study_course`" not in body


async def test_the_models_skill_pick_is_dropped_when_the_skill_says_not_for_this(tmp_path):
    import json

    from tests.test_onebrain import _nollm, u

    from kai.onebrain.brain import Brain
    from kai.onebrain.catalog import skill_cards
    from kai.onebrain.request import Request
    d = tmp_path / "skills" / "learn-new-topic"
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text("---\nname: learn-new-topic\ndescription: a learning plan for a topic\nwhen_to_use: learn a topic\nexamples: how do I learn MCP\n"
                                "negative_phrases: what is, define\ntools: web_search\n---\n1. Plan it.\n", encoding="utf-8")
    (d / "meta.json").write_text(json.dumps({"status": "active"}), encoding="utf-8")
    cat = Catalog(list(Catalog.build().all()) + skill_cards(tmp_path / "skills"))
    for text, want in (("what is intent driven development?", ""), ("how do I learn intent driven development", "1. Plan it.")):
        b = Brain(_nollm, catalog=cat, understand=u(text, "answer", use="skill:learn-new-topic"))
        dec = await b.decide(Request.from_text(text))
        assert (want in dec.playbook) if want else dec.playbook == "", (text, dec.playbook)

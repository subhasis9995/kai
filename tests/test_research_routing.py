"""PR-11 / R-9: the deep_research card, the /research hint, the skill card, and who wins close calls."""
from pathlib import Path

from kai.onebrain import routing_eval as R
from kai.onebrain.catalog import Catalog
from kai.onebrain.request import Request, parse_hints
from kai.onebrain.selector import Selector

GOLDEN = Path("tests/golden/routing_research.jsonl")


def test_card_present_and_curated():
    c = Catalog.build().get("deep_research")
    assert c is not None and c.kind == "agent" and c.risk == "WRITE_LOCAL" and c.latency == "background"
    assert len(c.examples) >= 3 and len(c.triggers) >= 4


def test_slash_hints():
    assert parse_hints("/research EV batteries in India") == ("EV batteries in India", ("deep_research",), "", "research")
    req = Request.from_text("/research Rust")
    assert req.origin == "slash" and req.hints == ("deep_research",) and req.text == "Rust"
    assert R.slash_baseline("/research x") == ["deep_research"]


def test_golden_set_picks_deep_research_first():
    rows = R.load(GOLDEN)
    assert len(rows) >= 12
    sel = Selector(Catalog.build())
    for r in rows:
        res = sel.select(Request.from_text(r["text"]).text)
        assert res.top == "deep_research", f"{r['text']!r}: got {res.top}"
        assert res.strong, f"{r['text']!r}: not strong ({res.as_meta()})"


def test_close_calls_go_to_the_right_capability():
    sel = Selector(Catalog.build())
    for text, want in (("I want to study Docker networking from scratch", "study_course"), ("write a technical blog on Kafka rebalancing", "blog_write"),
                       ("analyse the stock of Reliance Industries", "stock_analysis"), ("make a course on the French Revolution", "study_course")):
        s = sel.select(text)
        assert s.top == want, (text, s.top)
    for text in ("I read a research paper yesterday", "research shows coffee is fine", "what is the weather today", "write a blog about my research"):
        s = sel.select(text)
        assert not (s.strong and s.top == "deep_research"), (text, s.as_meta())


def test_the_skill_is_in_the_skill_library_and_becomes_a_catalog_card_the_brain_can_read():
    from kai.skills import SkillLibrary
    lib = SkillLibrary(Path("."))
    row = next(x for x in lib.all_skills() if x["name"] == "deep-research")
    assert row["status"] == "active" and "competitor" in row["description"]
    card = Catalog.build(skills_dir=Path("src/ai/skills")).get("skill:deep-research")
    assert card is not None and card.kind == "skill" and card.healthy
    assert "deep_research" in card.tools and "pause" in card.body and len(card.examples) >= 4


async def test_the_brain_starts_a_strong_request_as_an_agent_with_no_model_call():
    from kai.onebrain.brain import Brain

    async def nollm(kind, prompt):
        raise AssertionError("no model call expected")

    b = Brain(nollm, catalog=Catalog.build())
    plain = await b.decide(Request.from_text("do a deep research on solid state batteries"))
    assert (plain.shape, plain.capability) == ("agent", "deep_research") and plain.arg == "do a deep research on solid state batteries"
    slash = await b.decide(Request.from_text("/research solid state batteries"))
    assert (slash.shape, slash.capability, slash.arg) == ("agent", "deep_research", "solid state batteries")

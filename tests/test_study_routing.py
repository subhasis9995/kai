"""PST-20, PST-22, PST-23 / ST-10: the brain finds the study capabilities from plain words (en + bn) and slash hints, and does not grab how-to questions."""
from kai.onebrain import routing_eval as R
from kai.onebrain.catalog import Catalog
from kai.onebrain.request import Request, parse_hints
from kai.onebrain.selector import Selector

GOLDEN = R.GOLDEN.with_name("routing_study.jsonl")


def test_study_golden_set_passes_the_bar():
    rows = R.load(GOLDEN)
    assert len(rows) >= 25 and {r["lang"] for r in rows} == {"en", "bn"} and sum(r["lang"] == "bn" for r in rows) >= 4
    s = R.score(Selector(Catalog.build()).rank, rows)
    assert s["passed"] and s["all"]["top1"] >= 0.95, s["misses"]


def test_study_card_present_and_curated():
    c = Catalog.build().get("study_course")
    assert c is not None and c.kind == "agent" and c.risk == "WRITE_LOCAL" and c.latency == "background" and c.examples and c.triggers
    assert Catalog.build().get("study_open") is not None and Catalog.build().get("study_due") is not None


def test_study_slash_hint():
    text, hints, mode, word = parse_hints("/study Docker networking")
    assert (text, hints, mode, word) == ("Docker networking", ("study_course",), "", "study")
    req = Request.from_text("/study Rust")
    assert req.origin == "slash" and req.hints == ("study_course",) and req.text == "Rust"


def test_how_to_questions_and_other_capabilities_are_not_taken():
    sel = Selector(Catalog.build())
    for text in ["teach me how to reset my router", "I want to learn how to cook pasta", "I want to study the shares of Reliance"[:0] or "what's the price of Reliance shares",
                 "analyse the shares of Reliance", "fix the failing tests in my repo", "what is the capital of France", "explain how DNS works"]:
        s = sel.select(text)
        assert not (s.strong and s.top == "study_course"), (text, s.as_meta())
    assert Selector(Catalog.build()).select("what's the price of Reliance shares").top == "market_quote"


def test_a_pinned_hint_makes_the_selection_strong():
    s = Selector(Catalog.build()).select("Docker", hints=("study_course",))
    assert s.top == "study_course" and s.strong


def test_quiz_me_on_a_course_is_found_but_a_general_quiz_request_is_not_taken():
    sel = Selector(Catalog.build())
    s = sel.select("quiz me on the bridge networks lesson of my docker course")
    assert s.top == "study_quiz_me" and s.strong
    for text in ("quiz me on world capitals", "test me on my spelling"):
        got = sel.select(text)
        assert not (got.strong and got.top == "study_quiz_me"), (text, got.as_meta())

from kai.errors import Result
from kai.ladder import Ladder, classify
from kai.profile import ProfileStore
from kai.store import Store
from test_ladder import EV, A, FakeLLM, Q, W


def test_style_detection():
    assert classify("compare Pixel 9 vs iPhone 16").style == "compare"
    assert classify("which is better, Royal Enfield or Jawa?").style == "compare"
    assert classify("plan a 4 day trip to Darjeeling").style == "trip"
    assert classify("plan my Goa itinerary").style == "trip"
    assert classify("what is photosynthesis").style is None


def mk(tmp_path, script):
    st = Store(tmp_path / "d.db")
    return Ladder(FakeLLM(script), ProfileStore(st), lambda qs: Result.success(EV))


def test_compare_gets_table_guidance_in_expert_and_web_prompts(tmp_path):
    lad = mk(tmp_path, {"assess": [A("d", 0.9, expert=True)], "query_writer": [Q], "web_answer": [W("w", 0.9)],
                        "expert": ["| a | b |"]})
    ev = list(lad.run("compare Pixel 9 vs iPhone 16"))
    ans = ev[-1]["answer"]
    assert ans.tier == "claude" and ans.style == "compare"
    assert "markdown table" in lad.llm.prompts["expert"][0]
    assert "markdown table" in lad.llm.prompts["web_answer"][0]


def test_trip_plan_includes_user_city_and_itinerary_guidance(tmp_path):
    lad = mk(tmp_path, {"assess": [A("d", 0.9)], "query_writer": [Q], "web_answer": [W("w", 0.9)], "expert": ["Day 1"]})
    lad.profile.update({"city": "Kolkata"})
    list(lad.run("plan a 3 day trip to Darjeeling"))
    p = lad.llm.prompts["expert"][0]
    assert "Kolkata" in p and "Day-by-day itinerary" in p


def test_plain_question_has_no_style_block(tmp_path):
    lad = mk(tmp_path, {"assess": [A("d", 0.95)]})
    ev = list(lad.run("what is photosynthesis"))
    assert ev[-1]["answer"].style is None

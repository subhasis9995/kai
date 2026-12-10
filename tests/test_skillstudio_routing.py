"""PSK-15: the candidate must be picked for its own requests, not for look-alikes, and must not steal anyone else's."""
from kai.onebrain.catalog import Capability, Catalog
from kai.skillstudio.author import Draft
from kai.skillstudio.routing_check import check_routing

CAT = Catalog([
    Capability("stock_analysis", description="full fundamental review of a stock share company", examples=("analyse Reliance stock", "should I buy Tata shares"),
               triggers=(r"stock analysis",)),
    Capability("mail_search", description="search my email inbox for messages", examples=("find mail from Priya", "search my inbox for invoices")),
    Capability("skill:gardening", kind="skill", description="water and prune the garden plants", examples=("water the plants", "prune the roses")),
])


def mk(**over) -> Draft:
    d = dict(name="standup-summary", description="summarise my daily standup notes into done next and blockers",
             when_to_use="daily standup", examples=["summarise my standup", "standup summary notes"], triggers=[], negative_phrases=["what is a standup"],
             tools=[], body="1. Read the notes.", positive=["summarise my standup notes", "give me a standup summary", "standup notes into done next blockers"],
             negative=["what is a standup", "analyse Reliance stock", "water the plants"], sample_input="summarise my standup", acceptance=["judge: ok"])
    d.update(over)
    return Draft(**d)


def test_a_well_formed_candidate_routes_and_regresses_nothing():
    r = check_routing(mk(), CAT)
    assert r.ok, r.notes()
    assert r.positives_passed == 3 and r.negatives_passed == 3 and r.regressions == []
    assert r.probes > 0


def test_a_positive_prompt_that_does_not_pick_it_fails():
    r = check_routing(mk(positive=["summarise my standup notes", "completely unrelated words here", "give me a standup summary"]), CAT)
    assert not r.ok and r.positives_passed == 2
    assert any("completely unrelated" in x for x in r.failures())


def test_a_negative_prompt_that_picks_it_fails():
    r = check_routing(mk(negative=["summarise my standup notes please", "what is a standup", "water the plants"], negative_phrases=[]), CAT)
    assert not r.ok and "summarise my standup notes please" in " ".join(r.failures())


def test_negative_phrases_keep_a_lookalike_away():
    r = check_routing(mk(negative=["what is a standup", "what is a standup meeting", "water the plants"]), CAT)
    assert r.negatives_passed == 3


def test_a_skill_that_only_duplicates_a_stronger_capability_does_not_win_its_own_prompts():
    dup = mk(description="analyse stock share company fundamental review Reliance Tata", examples=["analyse Reliance stock", "should I buy Tata shares"],
             positive=["analyse Reliance stock", "should I buy Tata shares", "review a company share"])
    r = check_routing(dup, CAT)
    assert not r.ok and r.regressions == [] and any("picked stock_analysis" in x for x in r.failures())


def test_a_greedy_trigger_is_caught_through_the_regression_probes():
    r = check_routing(mk(triggers=[r"\b(?:stock|inbox|plants)\b"]), CAT)
    assert not r.ok and r.regressions


def test_editing_a_skill_is_compared_against_its_old_self():
    cur = Catalog([*CAT.all()])
    r = check_routing(mk(name="gardening", description="water and prune the garden plants and roses", examples=["water the plants", "prune the roses"],
                         positive=["water the plants", "prune the roses", "garden plants water"], negative=["analyse Reliance stock", "find mail from Priya",
                         "what is a standup"], negative_phrases=[]), cur)
    assert r.ok, r.notes()


def test_extra_probes_are_included():
    assert check_routing(mk(), CAT, extra_probes={"water my garden plants": "skill:gardening"}).probes == 7
    greedy = mk(triggers=["plants"])
    r = check_routing(greedy, CAT, extra_probes={"my plants need water": "skill:gardening"})
    assert any("my plants need water" in x for x in r.failures())

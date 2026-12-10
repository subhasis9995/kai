"""PD-71 / DB-L5: brain evals - fixed scenarios, stored scores, one card when a score drops more than 5 points."""

from kai import brain
from kai.brain_eval import BrainEval, run_scenarios
from kai.cards import CardStore
from kai.store import Store


def test_scenarios_score_100_on_healthy_code():
    s = run_scenarios()
    assert set(s) == {"recall", "paraphrase", "entity_link", "contradiction", "ranking", "plan_quality", "freshness"}
    assert all(v == 100.0 for v in s.values()), s


def test_paraphrase_recall_needs_the_semantic_floor(monkeypatch):
    """AG-19: with no word in common, 0.65 x cos x confidence falls under the gate; max(cos, comb) keeps the memory."""
    from kai.brain_eval import _paraphrase
    assert _paraphrase() == 100.0
    monkeypatch.setattr(brain.Brain, "_semantic_floor", lambda self: False)
    assert _paraphrase() < 100.0


def test_run_stores_results_and_first_run_raises_no_card(tmp_path):
    st = Store(tmp_path / "d.db")
    ev = BrainEval(st, CardStore(st))
    r = ev.run("2026-10-07")
    assert r["total"] == 100.0 and r["regressions"] == [] and ev.history()[0]["total"] == 100.0
    assert CardStore(st).list(category="brain-eval") == []


def test_injected_regression_raises_exactly_one_card(tmp_path, monkeypatch):
    st = Store(tmp_path / "d.db")
    cards = CardStore(st)
    ev = BrainEval(st, cards)
    ev.run("2026-10-07")
    monkeypatch.setattr(brain.Brain, "_weight", lambda self, *a, **k: 0.0)   # recall now scores everything 0
    r = ev.run("2026-10-08")
    assert any(x["scenario"] == "recall" for x in r["regressions"])
    ev.run("2026-10-08")                                                       # same day again: still one card
    cs = cards.list(category="brain-eval")
    assert len(cs) == 1 and "recall" in cs[0]["body"] and cs[0]["day"] == "2026-10-08"


def test_small_wobble_is_not_a_regression(tmp_path):
    st = Store(tmp_path / "d.db")
    ev = BrainEval(st, CardStore(st))
    ev.run("2026-10-07")
    with st.conn:   # pretend the previous run scored 3 points higher: within tolerance
        st.conn.execute("update brain_eval set scores=replace(scores, '100.0', '103.0')")
    assert ev.run("2026-10-08")["regressions"] == []


def test_cli_prints_scores(capsys):
    from kai.brain_eval import main
    assert main([]) == 0
    out = capsys.readouterr().out
    assert "recall" in out and "total" in out

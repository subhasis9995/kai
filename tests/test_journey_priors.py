import pytest

from kai.onebrain.brain import Brain, Decision, rule_tree
from kai.onebrain.catalog import Capability, Catalog
from kai.onebrain.journey import JourneyStore
from kai.onebrain.request import Request
from kai.store import Store


def test_offered_tool_not_credited_and_unrated_done_is_half(tmp_path):
    st = Store(tmp_path / "test.db")
    journeys = JourneyStore(st)

    # 1. Start a journey with a capability and separate offered tools
    jid1 = journeys.start(
        origin="chat",
        query="do finance",
        capabilities=["fin_tool"],
        offered=["calc_tool", "weather_tool"],
    )
    # Finish with no feedback (unrated done)
    journeys.finish(jid1, "done")

    priors1 = journeys.priors()
    # Offered tools should not be in priors
    assert "calc_tool" not in priors1
    assert "weather_tool" not in priors1
    # Unrated done gives success weight 0.5: (1.0 + 0.5) / (2.0 + 1.0) = 0.5
    assert priors1.get("fin_tool") == 0.5

    # 2. Add a journey with explicit thumbs-up feedback
    from kai.feedback import FeedbackStore
    FeedbackStore(st).add(target="answer", ref="42", signal="up")
    jid2 = journeys.start(
        origin="chat",
        query="another finance",
        capabilities=["fin_tool"],
        offered=["calc_tool"],
    )
    journeys.finish(jid2, "done", message_id=42)

    priors2 = journeys.priors()
    # Now successes = 1.0 + 0.5 + 1.0 = 2.5, trials = 2.0 + 1.0 + 1.0 = 4.0 -> 2.5 / 4.0 = 0.625
    assert priors2.get("fin_tool") == 0.625
    assert "calc_tool" not in priors2


@pytest.mark.asyncio
async def test_5_finishes_in_a_row_catalog_built_once(tmp_path):
    st = Store(tmp_path / "test.db")
    journeys = JourneyStore(st)

    build_count = 0

    def make_catalog():
        nonlocal build_count
        build_count += 1
        return Catalog([
            Capability("tool_a", "Tool A description"),
        ])

    brain = Brain(llm=None, catalog_fn=make_catalog, journeys=journeys)

    async def fake_runner(d):
        yield {"type": "final", "text": "ok", "message": {"id": 1}}

    # Execute 5 handle runs
    for i in range(5):
        brain.catalog()
        req = Request(f"task {i}")
        d = Decision(req, "reply", f"task {i}", capability="tool_a", plan=rule_tree(f"task {i}", "reply", "tool_a"))
        events = [ev async for ev in brain.handle(req, fake_runner, decision=d)]
        assert len(events) >= 1

    # Catalog should only have been built once
    assert build_count == 1

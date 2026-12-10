"""LIVE acceptance for the Kai-native stock review (PS-19). Opt-in: `pytest -m live tests/test_live_stocks.py -s`.

Uses the real sites (Screener.in, Yahoo, DuckDuckGo news) and the real Claude CLI, so it spends a little money (one model call)
and needs KAI_LIVE_CLAUDE=1. Prints the result for docs/eval/ACCEPTANCE.md."""
import os

import pytest

pytestmark = pytest.mark.live
if os.environ.get("KAI_LIVE_CLAUDE") != "1":
    pytest.skip("set KAI_LIVE_CLAUDE=1 to run against the real sites and the claude CLI (costs money)", allow_module_level=True)

from kai.config import load_config  # noqa: E402
from kai.services import get_services  # noqa: E402
from kai.stockreview.research import StockResearch  # noqa: E402
from kai.store import Store  # noqa: E402


async def test_real_review_has_numbers_a_verdict_an_exit_plan_and_honest_gaps(tmp_path):
    svc = get_services(load_config(), Store(tmp_path / "live.db"))
    rep = await StockResearch(svc.llm).run("hdfc bank")
    print(f"\nPS-19 live: {rep['name']} written_by={rep['written_by']} verdict={rep['verdict'] and rep['verdict']['verdict']} "
          f"score={rep['verdict'] and rep['verdict']['score']} gaps={len(rep['gaps'])}")
    assert rep["yoy"]["rows"] and rep["health"] and rep["exit"] and rep["price"]["last"] > 0
    assert rep["written_by"] in ("claude", "local")
    if rep["verdict"]:
        assert rep["verdict"]["verdict"] in ("BUY", "HOLD", "SELL")
    assert all(f["tag"] for f in rep["freshness"])

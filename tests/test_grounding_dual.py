from unittest.mock import MagicMock

import pytest

from kai.errors import Result
from kai.grounding_dual import DualStreamGrounding
from kai.grounding_google import GroundingResult


async def test_dual_grounding_both_succeed_computes_corroboration():
    # Mock DDG search returning Result.success
    mock_ddg = MagicMock()
    mock_ddg.return_value = Result.success([
        {"title": "OpenAI announces GPT-5 in 2026", "url": "https://techcrunch.com/gpt5", "snippet": "OpenAI launched GPT-5 today."},
        {"title": "GPT-5 benchmark details", "url": "https://arxiv.org/abs/2609.9999", "snippet": "Technical evaluation of GPT-5."}
    ])

    # Mock Google Grounding returning GroundingResult
    mock_google = MagicMock()
    mock_google.search.return_value = GroundingResult(
        available=True,
        text="OpenAI has released GPT-5 in September 2026.",
        sources=[
            {"title": "TechCrunch: GPT-5", "url": "https://techcrunch.com/gpt5", "snippet": ""},
            {"title": "Wired: Inside GPT-5", "url": "https://wired.com/story/gpt5", "snippet": ""}
        ],
        queries=["OpenAI GPT-5 release 2026"],
        engine="google"
    )

    dg = DualStreamGrounding(google=mock_google, ddg_fn=mock_ddg)
    res = await dg.search("OpenAI GPT-5 2026")

    assert res.ok
    assert res.tier == "dual_verified"
    assert res.corroboration_score > 0.0
    # Overlapping url https://techcrunch.com/gpt5 is tagged as 'both'
    urls_to_engine = {s["url"]: s["engine"] for s in res.sources}
    assert urls_to_engine["https://techcrunch.com/gpt5"] == "both"
    assert "https://wired.com/story/gpt5" in urls_to_engine
    assert "https://arxiv.org/abs/2609.9999" in urls_to_engine
    assert len(res.sources) == 3  # 4 total - 1 duplicate = 3


async def test_dual_grounding_google_fails_falls_back_to_ddg():
    mock_ddg = MagicMock()
    mock_ddg.return_value = Result.success([
        {"title": "Local news report", "url": "https://news.org/story", "snippet": "Event happened today."}
    ])

    mock_google = MagicMock()
    mock_google.search.return_value = GroundingResult(
        available=False,
        error="Quota exceeded",
        engine="google"
    )

    dg = DualStreamGrounding(google=mock_google, ddg_fn=mock_ddg)
    res = await dg.search("event today")

    assert res.ok
    assert res.tier == "duckduckgo"
    assert len(res.sources) == 1
    assert res.sources[0]["engine"] == "duckduckgo"
    assert res.corroboration_score == 0.0


async def test_dual_grounding_ddg_fails_falls_back_to_google():
    from kai.errors import ProviderDown
    mock_ddg = MagicMock()
    mock_ddg.return_value = Result.failure(ProviderDown("DDG bot blocked"))

    mock_google = MagicMock()
    mock_google.search.return_value = GroundingResult(
        available=True,
        text="Official event verification by Google Grounding.",
        sources=[
            {"title": "Google Source", "url": "https://google.com/verified", "snippet": ""}
        ],
        engine="google"
    )

    dg = DualStreamGrounding(google=mock_google, ddg_fn=mock_ddg)
    res = await dg.search("event today")

    assert res.ok
    assert res.tier == "google"
    assert len(res.sources) == 1
    assert res.sources[0]["engine"] == "google"


async def test_dual_grounding_both_fail():
    from kai.errors import ProviderDown
    mock_ddg = MagicMock()
    mock_ddg.return_value = Result.failure(ProviderDown("DDG down"))

    mock_google = MagicMock()
    mock_google.search.return_value = GroundingResult(
        available=False,
        error="Google network error",
        engine="google"
    )

    dg = DualStreamGrounding(google=mock_google, ddg_fn=mock_ddg)
    res = await dg.search("event today")

    assert not res.ok
    assert res.tier == "none"
    assert res.sources == []


async def test_streams_run_concurrently_and_cancellation_propagates():
    import asyncio
    from unittest.mock import MagicMock
    started = []

    async def ddg(q, max_results=5, timeout=15.0):
        started.append("ddg")
        await asyncio.sleep(30)

    async def google_search(q, timeout=15.0):
        started.append("google")
        await asyncio.sleep(30)
    g = MagicMock()
    g.search = google_search
    dg = DualStreamGrounding(google=g, ddg_fn=ddg)
    t = asyncio.create_task(dg.search("q"))
    await asyncio.sleep(0.05)
    assert sorted(started) == ["ddg", "google"]          # both in flight at once
    t.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t


async def test_one_stream_raising_is_isolated():
    from unittest.mock import MagicMock

    from kai.grounding_google import GroundingResult

    def boom(q, max_results=5, timeout=15.0):
        raise RuntimeError("ddg down")
    g = MagicMock()
    g.search.return_value = GroundingResult(available=True, text="t", sources=[{"title": "T", "url": "https://a.com/x"}])
    res = await DualStreamGrounding(google=g, ddg_fn=boom).search("q")
    assert res.ok and res.tier == "google"

from unittest.mock import MagicMock

from kai.errors import Result
from kai.ladder import Answer, Ladder


class FakeGateway:
    def __init__(self, assess_resp="{}", web_resp="{}"):
        self.assess_resp = assess_resp
        self.web_resp = web_resp

    async def ask(self, kind, prompt, tier=None, ref="", feature=""):
        mock_r = MagicMock()
        mock_r.tier = tier or "local"
        mock_r.in_tokens = 50
        mock_r.out_tokens = 50
        if kind == "assess":
            mock_r.text = self.assess_resp
        elif kind == "query_writer":
            mock_r.text = '{"queries": ["OpenAI GPT-5 release"]}'
        elif kind == "web_answer":
            mock_r.text = self.web_resp
        else:
            mock_r.text = "Expert response from Claude."
        return mock_r


class FakeProfile:
    def context(self, user_text=""):
        return "User Profile Context"


async def test_ladder_uses_dual_grounding_evidence_and_preserves_engine_tags():
    # Evidence returns items with dual grounding metadata
    async def fake_evidence(queries):
        return Result.success([
            {"title": "TechCrunch: GPT-5", "url": "https://techcrunch.com/gpt5", "snippet": "GPT-5 released", "engine": "both"},
            {"title": "Google Source", "url": "https://google.com/news/gpt5", "snippet": "Verified date", "engine": "google"},
            {"title": "DDG Community", "url": "https://reddit.com/r/ai/gpt5", "snippet": "User testing", "engine": "duckduckgo"}
        ])

    assess_json = '{"answer": "Draft", "confidence": 0.3, "needs_web": true}'
    web_json = '{"answer": "OpenAI launched GPT-5 with zero errors.", "confidence": 0.95}'
    
    gw = FakeGateway(assess_resp=assess_json, web_resp=web_json)
    prof = FakeProfile()
    ladder = Ladder(gw, prof, fake_evidence)

    events = [e async for e in ladder.run("When was GPT-5 released?")]
    answer_event = next(e for e in events if e["type"] == "answer")
    ans: Answer = answer_event["answer"]

    assert ans.tier == "web"
    assert ans.confidence == 0.95
    assert "GPT-5" in ans.text
    assert len(ans.sources) == 3
    # Check that engine tags are preserved on sources
    engines = {s["url"]: s["engine"] for s in ans.sources}
    assert engines["https://techcrunch.com/gpt5"] == "both"
    assert engines["https://google.com/news/gpt5"] == "google"
    assert engines["https://reddit.com/r/ai/gpt5"] == "duckduckgo"

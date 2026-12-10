"""Explorer (PO-60..65, SPEC-onebrain OB-9): ideas from fresh outside signals, guarded, learned from feedback. Fakes only."""
import datetime
import json
import re
from types import SimpleNamespace

import pytest

from kai import feeds
from kai.cards import CardStore
from kai.feedback import FeedbackStore
from kai.onebrain.explorer import LENSES, Explorer, register_explore_tool
from kai.onebrain.journey import JourneyStore
from kai.store import Store
from kai.tools_registry import ToolRegistry

NOW = datetime.datetime(2026, 10, 9, 6, 0, tzinfo=datetime.UTC)


def ago(days):
    return (NOW - datetime.timedelta(days=days)).isoformat()


SIGNALS = [
    {"title": "agentkit / browser-use-lite", "url": "https://github.com/agentkit/browser-use-lite", "published": ago(0),
     "summary": "A 400-line browser agent for small local models", "source": "GitHub trending", "score": 1200, "kind": "repo"},
    {"title": "Qwen/Qwen4-4B-Instruct", "url": "https://huggingface.co/Qwen/Qwen4-4B-Instruct", "published": ago(2),
     "summary": "text-generation", "source": "Hugging Face trending models", "score": 900, "kind": "model"},
    {"title": "Speculative decoding for 4B models on laptops", "url": "https://huggingface.co/papers/2610.01234", "published": ago(10),
     "summary": "2.1x faster decoding with no quality loss", "source": "Hugging Face Papers", "score": 80, "kind": "paper"},
    {"title": "Somebody make an app that splits rent among flatmates with UPI", "url": "https://reddit.com/r/SomebodyMakeThis/x1",
     "published": ago(3), "summary": "Every month we fight over rent and electricity splits", "source": "Reddit", "score": 0, "kind": "app_gap"},
    {"title": "RBI allows UPI credit lines for small merchants", "url": "https://example.com/rbi-upi", "published": ago(1),
     "summary": "Small merchants can now offer credit on UPI", "source": "Economic Times", "score": 0, "kind": "news"},
    {"title": "Old snake game tutorial", "url": "https://example.com/old", "published": ago(40), "summary": "", "source": "x", "kind": "repo"},
]

DRAFT = [
    {"lens": "open_source", "title": "Run a browser agent on your laptop model", "whats_new": "agentkit/browser-use-lite is trending with a 400-line agent",
     "why_you": "you work on GenAI agents", "build": "wire it to a 4B model and automate one daily web chore", "tool": "browser-use-lite",
     "first_step": "clone it and run the demo", "effort": "hours", "cite": ["agentkit / browser-use-lite"]},
    {"lens": "learn_now", "title": "Learn speculative decoding", "whats_new": "a paper shows 2.1x faster decoding", "why_you": "local models are slow",
     "build": "try it with llama.cpp", "tool": "llama.cpp", "first_step": "read the paper abstract", "effort": "days", "cite": ["Speculative decoding for 4B models on laptops"]},
    {"lens": "app_gap", "title": "Rent split app with UPI", "whats_new": "people ask for 5000 features", "why_you": "Android gap",
     "build": "an app", "tool": "Flutter", "first_step": "sketch", "effort": "weeks", "cite": ["Somebody make an app that splits rent among flatmates with UPI"]},
    {"lens": "act_on_events", "title": "Offer UPI credit to your merchant clients", "whats_new": "RBI allowed UPI credit lines for small merchants",
     "why_you": "a timely consulting angle", "build": "a one-page explainer", "tool": "Canva", "first_step": "read the circular", "effort": "hours", "cite": [99]},
]


def numbered(reply: str, prompt: str) -> str:
    """Like a real model: cite the signals by the numbers the prompt gave them (titles in the draft -> [n])."""
    nums: dict = {}
    for m in re.finditer(r"^\[(\d+)\] (.+?) \(", prompt, re.M):
        nums.setdefault(m.group(2).strip(), int(m.group(1)))
    try:
        items = json.loads(reply)
    except ValueError:
        return reply
    for it in items:
        it["cite"] = [nums.get(c, c) if isinstance(c, str) else c for c in it.get("cite", [])]
    return json.dumps(items)


class FakeBrain:
    def __init__(self, reply):
        self.reply, self.calls = reply, []

    async def think(self, req, kind, prompt, **kw):
        self.calls.append((req.origin, kind, kw.get("tier"), prompt))
        return SimpleNamespace(text=numbered(self.reply, prompt))


@pytest.fixture
def st(tmp_path):
    s = Store(tmp_path / "x.db")
    FeedbackStore(s)
    JourneyStore(s)
    return s


def make(st, reply=json.dumps(DRAFT), items=SIGNALS):
    async def gather(sources, max_age_hours=0):
        gather.sources = sources
        return list(items), [{"source": "Product Hunt", "code": "TIMEOUT"}]
    profile = SimpleNamespace(get=lambda: SimpleNamespace(interests="generative AI agents, Android apps", role="GenAI engineer", goals="", industry="", about=""))
    cards = CardStore(st)
    brain = FakeBrain(reply)
    return Explorer(st, cards, brain, gather, profile=profile, journeys=JourneyStore(st), clock=lambda: NOW), cards, brain


async def test_run_turns_fresh_signals_into_guarded_cited_idea_cards(st):
    ex, cards, brain = make(st)
    out = await ex.run("2026-10-09")
    assert out["ideas"] == 2 and out["failures"] and out["fresh"] == 5   # the 40-day-old item is not fresh
    assert brain.calls[0][:3] == ("schedule", "explore", "claude")
    reasons = " | ".join(out["dropped"])
    assert "numbers not in the source (5000)" in reasons and "no fresh source cited" in reasons
    made = cards.list(kind="idea")
    by = {c["category"]: c for c in made}
    assert set(by) == {"Open source", "Learn now"}
    oss = by["Open source"]
    assert "**What's new:**" in oss["body"] and "[1]" in oss["body"] and "**First step (30 min):**" in oss["body"] and "browser-use-lite" in oss["body"]
    assert oss["sources"][0]["url"] == "https://github.com/agentkit/browser-use-lite"


async def test_signals_shown_once_are_not_shown_again(st):
    ex, cards, _ = make(st)
    await ex.run("2026-10-09")
    assert all(i["url"] not in {"https://github.com/agentkit/browser-use-lite"} for i in ex.filter(SIGNALS))


async def test_only_one_idea_may_extend_past_work(st):
    js = JourneyStore(st)
    for q in ("run a browser agent on my laptop model with a small model", "learn speculative decoding faster local models paper"):
        js.finish(js.start(origin="chat", query=q, shape="loop"), "done")
    ex, cards, _ = make(st)
    out = await ex.run("2026-10-09")
    assert out["ideas"] == 1 and any("another idea about past work" in d for d in out["dropped"])


async def test_novelty_ranks_unfamiliar_signals_first(st):
    js = JourneyStore(st)
    js.finish(js.start(origin="chat", query="agentkit browser-use-lite browser agent small local models", shape="loop"), "done")
    ex, _, _ = make(st)
    ranked = ex.rank(ex.filter(SIGNALS), ex.past_topics(), ex.profile_text())
    oss = ranked["open_source"]
    assert oss[0]["url"].startswith("https://huggingface.co/Qwen")   # the repo the user already worked on drops below the new model


async def test_avoided_topics_and_repeats_are_dropped(st):
    st.set_setting("explore.avoid", ["speculative decoding"])
    ex, cards, _ = make(st)
    cards.add("2026-10-01", "idea", "Run a browser agent on your laptop model", "", "Open source")
    out = await ex.run("2026-10-09")
    assert out["ideas"] == 0


async def test_feedback_moves_lens_weights_and_cools_topics(st):
    ex, cards, _ = make(st)
    await ex.run("2026-10-09")
    made = {c["category"]: c for c in cards.list(kind="idea")}
    fb = FeedbackStore(st)
    fb.add("card", str(made["Open source"]["id"]), "up")
    fb.add("card", str(made["Learn now"]["id"]), "down", note="no papers please")
    w = ex.learn()
    assert w["open_source"] > 1.0 and w["learn_now"] < 1.0
    assert "no papers please" in ex.avoid()
    assert ex.learn() == {}   # feedback is read once


async def test_model_failure_on_h1_falls_back_to_local(st):
    from kai.errors import ProviderDown

    class Flaky(FakeBrain):
        async def think(self, req, kind, prompt, **kw):
            self.calls.append(kw.get("tier"))
            if kw.get("tier") == "claude":
                raise ProviderDown("claude down")
            return SimpleNamespace(text=numbered(json.dumps(DRAFT[:1]), prompt))
    ex, cards, _ = make(st)
    ex.brain = Flaky("")
    out = await ex.run("2026-10-09")
    assert ex.brain.calls == ["claude", "local"] and out["ideas"] == 1


async def test_no_fresh_signals_means_no_ideas_and_no_model_call(st):
    ex, cards, brain = make(st, items=[SIGNALS[-1]])
    out = await ex.run("2026-10-09")
    assert out["ideas"] == 0 and brain.calls == []


async def test_explore_tool_runs_once_per_day(st):
    ex, cards, brain = make(st)
    reg = ToolRegistry()
    register_explore_tool(reg, ex)
    text = await reg.call("explore_ideas", {})
    assert "Open source" in text and len(brain.calls) == 1
    await reg.call("explore_ideas", {})
    assert len(brain.calls) == 1   # today's ideas are reused


def test_every_lens_has_signal_kinds_the_sources_provide():
    kinds = {s["kind"] for s in feeds.sources_for("explore")}
    for lens in LENSES.values():
        assert set(lens.kinds) & kinds, lens.key


def test_gh_trending_and_hf_models_parsers():
    html = ('<article class="Box-row"><h2 class="h3 lh-condensed"><a href="/agentkit/browser-use-lite">x</a></h2>'
            '<p class="col-9 color-fg-muted my-1 pr-4">A tiny agent</p><span>1,234 stars today</span></article>')
    [r] = feeds.parse_gh_trending(html, "GitHub trending")
    assert r["url"] == "https://github.com/agentkit/browser-use-lite" and r["score"] == 1234 and r["kind"] == "repo" and r["summary"] == "A tiny agent"
    [m] = feeds.parse_hf_models(json.dumps([{"id": "Qwen/Qwen4-4B", "createdAt": "2026-10-07T00:00:00Z", "trendingScore": 50,
                                             "pipeline_tag": "text-generation"}]), "Hugging Face trending models")
    assert m["url"] == "https://huggingface.co/Qwen/Qwen4-4B" and m["kind"] == "model" and m["published"].startswith("2026-10-07")
    [s] = feeds.parse_hf_models(json.dumps([{"id": "x/demo"}]), "Hugging Face trending spaces")
    assert s["url"] == "https://huggingface.co/spaces/x/demo" and s["kind"] == "space"


async def test_dates_of_the_cited_signal_are_not_invented_numbers(st):
    """Live run 2026-10-09: every idea quoted its signal's date ("released 2026-10-08") and the number guard dropped all five."""
    draft = [dict(DRAFT[0], whats_new="trending since " + ago(0)[:10] + " with a 400-line agent")]
    ex, cards, _ = make(st, reply=json.dumps(draft))
    out = await ex.run("2026-10-09")
    assert out["ideas"] == 1, out["dropped"]


async def test_links_the_model_made_up_are_removed(st):
    draft = [dict(DRAFT[0], tool="browser-use-lite (https://github.com/made/up)", build="see https://github.com/agentkit/browser-use-lite")]
    ex, cards, _ = make(st, reply=json.dumps(draft))
    await ex.run("2026-10-09")
    body = cards.list(kind="idea")[0]["body"]
    assert "made/up" not in body and "https://github.com/agentkit/browser-use-lite" in body

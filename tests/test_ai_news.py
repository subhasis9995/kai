import datetime
import json

import pytest

from kai.ai_news import AINews, rank
from kai.audit import Audit
from kai.cards import CardStore
from kai.errors import ProviderDown
from kai.gateway_llm import Reply
from kai.profile import ProfileStore
from kai.store import Store

DAY = datetime.date(2026, 9, 25)


def it(title, source, score=0, pub="2026-09-25T01:00:00+00:00", summary="Abstract text about the work."):
    return {"title": title, "url": "https://x/" + title.replace(" ", "-"), "published": pub, "summary": summary,
            "source": source, "score": score}


ITEMS = [it("Scaling laws for agents", "arXiv cs.AI"), it("Tiny Reasoners", "Hugging Face Papers", score=80),
         it("New model released", "OpenAI"), it("Show HN local LLM box", "Hacker News", score=150),
         it("A boring paper", "arXiv cs.CL"), it("Another paper", "arXiv cs.AI")]


class LLM:
    def __init__(self, out=None, fail=False):
        self.out, self.fail, self.prompts = out, fail, []

    def ask(self, kind, prompt, **kw):
        self.prompts.append(prompt)
        if self.fail:
            raise ProviderDown("down")
        return Reply(self.out, "local", "local", "m", 50, 30, 5)


def mk(tmp_path, llm, items=ITEMS, failures=()):
    st = Store(tmp_path / "d.db")
    ps = ProfileStore(st)
    return AINews(CardStore(st), ps, llm, lambda cat, city, lang: (list(items), list(failures)), Audit(st))


def test_rank_prefers_labs_and_popular_over_plain_arxiv():
    order = [i["title"] for i in rank(ITEMS)]
    assert order[0] in ("New model released", "Show HN local LLM box", "Tiny Reasoners")
    assert order.index("A boring paper") > order.index("Tiny Reasoners")


async def test_digest_and_item_cards_created(tmp_path):
    out = json.dumps({"summary": ["- Labs shipped new models [3]", "- Small reasoners rise [2]"],
                      "gists": {str(i): f"gist {i}" for i in range(1, 7)}})
    a = mk(tmp_path, LLM(out))
    n = await a.run(DAY)
    cards = a.cards.list(day="2026-09-25", kind="ai")
    assert n == len(cards) and any(c["category"] == "digest" for c in cards)
    digest = [c for c in cards if c["category"] == "digest"][0]
    assert "Labs shipped" in digest["body"] and digest["tier"] == "local"
    items = [c for c in cards if c["category"] != "digest"]
    assert 1 <= len(items) <= 6 and all(c["sources"][0]["url"].startswith("https://x/") for c in items)
    assert any("gist" in c["body"] for c in items)


async def test_prompt_contains_only_fetched_titles_and_is_numbered(tmp_path):
    llm = LLM(json.dumps({"summary": ["- x [1]"], "gists": {}}))
    a = mk(tmp_path, llm)
    await a.run(DAY)
    p = llm.prompts[0]
    assert "[1] " in p and all(t in p for t in ("Tiny Reasoners", "New model released"))


async def test_llm_failure_degrades_to_plain_cards(tmp_path):
    a = mk(tmp_path, LLM(fail=True))
    await a.run(DAY)
    cards = a.cards.list(day="2026-09-25", kind="ai")
    assert cards and any("Abstract text" in c["body"] for c in cards if c["category"] != "digest")
    digest = [c for c in cards if c["category"] == "digest"][0]
    assert digest["tier"] == "none" and "summary unavailable" in digest["body"].lower()


async def test_garbage_json_still_yields_cards(tmp_path):
    a = mk(tmp_path, LLM("not json at all"))
    await a.run(DAY)
    assert a.cards.list(day="2026-09-25", kind="ai")


async def test_idempotent_rerun_updates_not_duplicates(tmp_path):
    out = json.dumps({"summary": ["- a [1]"], "gists": {}})
    a = mk(tmp_path, LLM(out))
    await a.run(DAY)
    n1 = len(a.cards.list(day="2026-09-25", kind="ai"))
    await a.run(DAY)
    assert len(a.cards.list(day="2026-09-25", kind="ai")) == n1


async def test_no_items_and_source_failures_raise_for_retry(tmp_path):
    a = mk(tmp_path, LLM("{}"), items=[], failures=[{"source": "arXiv", "code": "PROVIDER_DOWN"}])
    with pytest.raises(ProviderDown):
        await a.run(DAY)


async def test_no_items_no_failures_is_quiet_info_card(tmp_path):
    a = mk(tmp_path, LLM("{}"), items=[], failures=[])
    await a.run(DAY)
    c = a.cards.list(day="2026-09-25")[0]
    assert c["kind"] == "info" and "no new" in c["body"].lower()


def test_skill_file_exists_and_loads():
    from pathlib import Path

    from kai.skills import SkillLibrary
    root = Path(__file__).resolve().parents[1]
    names = [s["name"] for s in SkillLibrary(root).all_skills()]
    assert "ai-news" in names


async def test_async_seams_and_cancellation(tmp_path):
    import asyncio

    class ALLM(LLM):
        async def ask(self, kind, prompt, **kw):
            await asyncio.sleep(30)
    a = mk(tmp_path, ALLM("{}"))
    t = asyncio.create_task(a.run(DAY))
    await asyncio.sleep(0.05)
    t.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t


def test_sync_caller_still_works(tmp_path):
    a = mk(tmp_path, LLM(json.dumps({"summary": ["- x"], "gists": {}})))
    assert a.run(DAY) >= 1


class KindLLM:
    """story -> per-article summaries; ai_digest -> JSON digest."""

    def __init__(self):
        self.calls = []

    def ask(self, kind, prompt, **kw):
        self.calls.append((kind, prompt))
        if kind == "story":
            n = prompt.count("\n[")
            return Reply("\n".join(f"[{i}] Plain summary {i}: what the lab released and why developers should care about it." for i in range(1, n + 1)),
                         "local", "local", "m", 5, 5, 1)
        return Reply(json.dumps({"summary": ["- Digest point [1]"], "gists": {}}), "local", "local", "m", 5, 5, 1)


async def test_ai_items_are_read_and_summarised_from_the_article(tmp_path):
    seen = []

    def enrich(items):
        seen.extend(items)
        return [{**i, "article": f"Full article for {i['title']}. It ships 3 new model sizes and an open licence. " * 4} for i in items]

    st = Store(tmp_path / "d.db")
    llm = KindLLM()
    a = AINews(CardStore(st), ProfileStore(st), llm, lambda cat, city, lang: (list(ITEMS), []), Audit(st), enrich=enrich)
    await a.run(DAY)
    assert len(seen) == len(ITEMS)
    story_prompts = [p for k, p in llm.calls if k == "story"]
    assert story_prompts and "Full article for" in story_prompts[0]
    lab = next(c for c in a.cards.list(day="2026-09-25", kind="ai") if c["title"] == "New model released")
    assert lab["body"].startswith("Plain summary")
    digest = next(c for c in a.cards.list(day="2026-09-25", kind="ai") if c["category"] == "digest")
    assert all(s["summary"].startswith("Plain summary") and s["basis"] == "article" for s in digest["sources"])

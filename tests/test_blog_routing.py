"""PBW-08, PBW-09: OneBrain routing tests for blog_write capability (en + bn, plain + slash)."""

from pathlib import Path

from kai.onebrain import routing_eval as R
from kai.onebrain.catalog import Catalog
from kai.onebrain.request import Request, parse_hints
from kai.onebrain.selector import Selector

GOLDEN = Path("tests/golden/routing_blog.jsonl")


def test_blog_card_present_and_curated():
    c = Catalog.build().get("blog_write")
    assert c is not None
    assert c.kind == "agent"
    assert c.risk == "WRITE_LOCAL"
    assert c.latency == "background"
    assert len(c.examples) >= 3
    assert len(c.triggers) >= 2


def test_blog_slash_hint():
    text, hints, mode, word = parse_hints("/blog Kafka cooperative rebalancing")
    assert (text, hints, mode, word) == ("Kafka cooperative rebalancing", ("blog_write",), "", "blog")
    req = Request.from_text("/blog Rust async runtime")
    assert req.origin == "slash" and req.hints == ("blog_write",) and req.text == "Rust async runtime"


def test_blog_golden_set_scores_high():
    rows = R.load(GOLDEN)
    assert len(rows) >= 10
    sel = Selector(Catalog.build())
    for r in rows:
        req = Request.from_text(r["text"])
        res = sel.select(req.text, hints=req.hints)
        assert res.top == "blog_write" or "blog_write" in [c.name for c in res.picks[:3]], f"Failed for: {r['text']}, got: {res.top}"


def test_a_plain_blog_request_is_a_strong_match_and_other_blog_words_are_not():
    sel = Selector(Catalog.build())
    for text in ("write a blog on jev", "write me a blog about Kubernetes operators", "create a blog post on Raft"):
        s = sel.select(text)
        assert s.strong and s.top == "blog_write", (text, s.as_meta())
    for text in ("build a blog website with Next.js", "fix the bug in my blog engine", "I read a blog about Go yesterday", "write a todo for the blog"):
        s = sel.select(text)
        assert not (s.strong and s.top == "blog_write"), (text, s.as_meta())


async def test_the_brain_starts_a_strong_blog_request_as_an_agent_with_no_model_call():
    from kai.onebrain.brain import Brain

    async def nollm(kind, prompt):
        raise AssertionError("no model call expected")

    b = Brain(nollm, catalog=Catalog.build())
    plain = await b.decide(Request.from_text("write a blog on jev"))
    assert (plain.shape, plain.capability, plain.arg) == ("agent", "blog_write", "write a blog on jev")
    slash = await b.decide(Request.from_text("/blog Jev"))
    assert (slash.shape, slash.capability, slash.arg) == ("agent", "blog_write", "Jev")

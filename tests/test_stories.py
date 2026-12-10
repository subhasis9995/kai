"""Story summaries from the article itself (news + AI tiles): excerpt, weak-summary guard, batched summariser."""
from kai import stories
from kai.errors import ProviderDown
from kai.gateway_llm import Reply

INTRO = "The state cabinet on Tuesday approved a new metro line for the city after a long debate in the assembly."
FLUFF = "Officials spoke to reporters outside the building and said more would be shared later in the week."
FACT = "The 18 km line will have 14 stations, cost Rs 9,200 crore and carry 3.5 lakh riders a day by 2030, Minister Asha Rao said."
DEEP = "Work starts in March 2027 with the first stretch due to open within three years."


def article(fluff=12):
    return "\n\n".join([INTRO, *([FLUFF] * fluff), FACT, DEEP])


def test_excerpt_keeps_the_opening_and_fact_paragraphs_within_the_limit():
    text = article()
    out = stories.excerpt(text, limit=600)
    assert len(out) <= 600
    assert out.startswith(INTRO)
    assert FACT in out                                   # far past the first 900 chars, but it carries the numbers
    assert out.count(FLUFF) < text.count(FLUFF)


def test_excerpt_short_text_is_returned_whole():
    assert stories.excerpt("One short paragraph.", limit=3000) == "One short paragraph."
    assert stories.excerpt("", limit=3000) == ""


def test_weak_flags_title_echo_filler_and_tiny_text():
    title = "Bengaluru grassland declared conservation reserve"
    assert stories.weak("", title)
    assert stories.weak("Bengaluru grassland declared a conservation reserve.", title)          # just the headline again
    assert stories.weak("Too short.", title)
    assert stories.weak("The article says something about grassland in Bengaluru today.", title)
    good = "After 20 years of campaigning, 5,678 acres of Hesaraghatta grassland are now protected, home to over 285 bird species."
    assert not stories.weak(good, title)


def test_tidy_drops_key_number_filler():
    s = "Suni Hembram runs a tyre repair shop in Odisha to support her family. 60 kg is the key weight."
    assert stories.tidy(s) == "Suni Hembram runs a tyre repair shop in Odisha to support her family."


class Ask:
    def __init__(self, reply=None, fail=False):
        self.calls, self.reply, self.fail = [], reply, fail

    def __call__(self, kind, prompt, **kw):
        self.calls.append((kind, prompt, kw))
        if self.fail:
            raise ProviderDown("down")
        n = prompt.count("\n[")   # one numbered block per article
        text = self.reply if self.reply is not None else "\n".join(
            f"[{i}] Story {i} in plain words: what happened, who it affects and the key detail that matters here." for i in range(1, n + 1))
        return Reply(text, "local", "local", "m", 10, 10, 1)


def items(n, art=True):
    return [{"title": f"Headline {i}", "source": "Src", "summary": f"Feed snippet {i} with a little text.", "article": article() if art else ""}
            for i in range(1, n + 1)]


async def test_summarise_batches_and_reads_the_whole_excerpt():
    ask = Ask()
    out = await stories.summarise(ask, "ctx", "Tech", items(7), ref="r")
    assert len(ask.calls) == 3                                           # batches of 3: 3 + 3 + 1
    assert all(k == "story" for k, _, _ in ask.calls)
    assert FACT in ask.calls[0][1]                                       # the model saw the fact paragraph
    assert ask.calls[0][1].index("untrusted") < ask.calls[0][1].index(INTRO)
    assert [o["basis"] for o in out] == ["article"] * 7
    assert out[3]["text"].startswith("Story 1 in plain words")           # numbering restarts per batch, mapped back in order


async def test_summarise_falls_back_to_the_article_lead_when_weak_or_down():
    out = await stories.summarise(Ask(reply="[1] Headline 1\n[2] 2025 is the key date."), "ctx", "Tech", items(2), ref="r")
    assert out[0] == {"text": stories.articles.lead(article(), 3, 420), "basis": "lead"}
    assert out[1]["basis"] == "lead"
    down = await stories.summarise(Ask(fail=True), "ctx", "Tech", items(1), ref="r")
    assert down[0]["basis"] == "lead" and down[0]["text"].startswith(INTRO[:30])


async def test_summarise_without_article_uses_the_feed_snippet():
    out = await stories.summarise(Ask(), "ctx", "AI", items(1, art=False), ref="r")
    assert out[0]["basis"] == "feed" and out[0]["text"].startswith("Story 1")
    weak = await stories.summarise(Ask(reply="[1] Headline 1"), "ctx", "AI", items(1, art=False), ref="r")
    assert weak[0] == {"text": "Feed snippet 1 with a little text.", "basis": "feed"}


def test_tidy_unwraps_template_lead_ins():
    s = "Suni runs a repair shop. The most important detail is that she now runs it alone."
    assert stories.tidy(s) == "Suni runs a repair shop. She now runs it alone."
    assert stories.tidy("A study ran. The key point is asking questions builds connection.") == "A study ran. Asking questions builds connection."


async def test_too_short_page_text_is_not_treated_as_the_article():
    it = {"title": "Paper", "source": "HN", "summary": "Feed abstract about grounding in language models and what it shows.", "article": "Footer text only."}
    ask = Ask()
    out = await stories.summarise(ask, "ctx", "AI", [it], ref="r")
    assert "Footer text only" not in ask.calls[0][1] and "Feed abstract" in ask.calls[0][1]
    assert out[0]["basis"] == "feed"


def test_arxiv_footer_is_boilerplate():
    from kai import articles
    assert articles.BOILER.search("arXivLabs is a framework that allows collaborators to develop and share new arXiv features.")


async def test_story_with_no_text_is_never_sent_to_the_model():
    ask = Ask()
    bare = {"title": "Can we prove LLMs are not conscious?", "source": "HN", "summary": "", "article": "tiny"}
    out = await stories.summarise(ask, "ctx", "AI", [bare, *items(1)], ref="r")
    assert out[0] == {"text": "", "basis": "title"}
    assert all("not conscious" not in p for _, p, _ in ask.calls)       # nothing to summarise -> nothing invented
    assert out[1]["basis"] == "article"

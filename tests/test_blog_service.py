"""PBW-06, PBW-12 / BW-3: BlogWriterService pipeline - stages, artifact, checkpoint + resume, cancel, restart, budget, tier escalation, session."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from kai.blog.service import BlogWriterService
from kai.blog.store import BlogStore
from kai.store import Store

RESEARCH = '{"summary": "Deep Kafka research summary", "sota_facts": ["Incremental cooperative rebalancing added in 2.4"]}'
VISUALS = '{"banner_prompt": "3D isometric render of Kafka cluster", "hld_diagram_prompt": "HLD", "hld_mermaid": "flowchart TD\\nBroker-->Consumer", "sequence_flow_prompt": "flow", "sequence_mermaid": "sequenceDiagram\\nConsumer->>Broker: JoinGroup"}'
CODE = '{"snippets": [{"title": "Consumer Config", "language": "java", "code": "props.put(X);", "explanation": "Configures cooperative rebalancing."}]}'
BODY = " ".join(["Kafka rebalancing moves partitions between consumers while the group keeps working."] * 20)
DRAFT = f"# Deep Dive: Kafka Incremental Cooperative Rebalancing\n\n## Introduction\n{BODY}"
FINAL = f"# Deep Dive: Kafka Incremental Cooperative Rebalancing\n\n*8 min read*\n\n## Introduction\n{BODY}"
REVISED = f"# Deep Dive: Kafka Rebalancing, Short Version\n\n{BODY}"
ANSWERS = {"blog_research": RESEARCH, "blog_visuals": VISUALS, "blog_code": CODE, "blog_writer": DRAFT, "blog_editor": FINAL, "blog_revise": REVISED}


class FakeGateway:
    """Same shape as GatewayLLM.ask(kind, prompt, *, tier, ref, feature) -> Reply; records every call."""

    def __init__(self, answers=None, tokens=(10, 10), gate: asyncio.Event | None = None, bad: dict | None = None):
        self.answers, self.tokens, self.gate, self.bad = dict(ANSWERS | (answers or {})), tokens, gate, bad or {}
        self.calls: list[tuple[str, str, str, str]] = []
        self.entered = asyncio.Event()

    async def ask(self, kind, prompt, *, tier=None, ref="", feature="", cache=False, fallback=None):
        self.calls.append((kind, tier, ref, feature))
        self.entered.set()
        if self.gate is not None:
            await self.gate.wait()
        text = self.answers[kind]
        if tier in self.bad.get(kind, ()):
            text = "not json at all"
        return SimpleNamespace(text=text, tier=tier or "claude", in_tokens=self.tokens[0], out_tokens=self.tokens[1])

    def kinds(self):
        return [c[0] for c in self.calls]


def make(tmp_path, gw=None, **kw):
    st = Store(tmp_path / "test_blog.db")
    gw = gw or FakeGateway()
    return BlogWriterService(st, llm=gw, workspace_root=tmp_path / "workspace", **kw), gw, st


@pytest.mark.asyncio
async def test_start_and_run_end_to_end(tmp_path):
    svc, gw, _ = make(tmp_path)
    bid = await svc.start(topic="Kafka cooperative rebalancing", session="sess_123", stack="Java, Kafka")
    assert bid.startswith("blog_")
    await svc.wait_post(bid)
    post = svc.store.get_post(bid)
    assert post["status"] == "ready"
    assert post["stage_done"] == ["researching", "visuals", "coding", "writing", "editing"]
    assert "banner_prompt" in post["visual_prompts"] and len(post["code_snippets"]) == 1
    assert post["slug"] == "kafka-cooperative-rebalancing"
    art = svc.workspace_root / "blogs" / post["slug"] / "README.md"
    assert "8 min read" in art.read_text(encoding="utf-8")
    assert {c[3] for c in gw.calls} == {"blog_writer"} and {c[2] for c in gw.calls} == {bid}   # ledger: feature + ref = job id


@pytest.mark.asyncio
async def test_cost_is_metered_per_post(tmp_path):
    svc, _, _ = make(tmp_path, FakeGateway(tokens=(1000, 1000)))
    bid = await svc.start(topic="Raft consensus")
    await svc.wait_post(bid)
    assert svc.store.get_post(bid)["cost"] > 0


@pytest.mark.asyncio
async def test_cancel_stops_the_task_and_nothing_revives_it(tmp_path):
    gate = asyncio.Event()
    svc, gw, _ = make(tmp_path, FakeGateway(gate=gate))
    bid = await svc.start(topic="Rust async runtime internals")
    await gw.entered.wait()
    row = await svc.cancel(bid)
    assert row["status"] == "cancelled"
    gate.set()
    await asyncio.sleep(0.05)
    assert svc.store.get_post(bid)["status"] == "cancelled"
    assert gw.kinds() == ["blog_research"]            # the pipeline did not carry on to the next stage


@pytest.mark.asyncio
async def test_restart_marks_interrupted_and_resume_skips_finished_stages(tmp_path):
    svc, _, st = make(tmp_path)
    bs = BlogStore(st)
    scope = {"topic": "Kafka rebalancing", "slug": "kafka-rebalancing", "blog_type": "deep_dive", "stack": "", "audience": "engineers"}
    bid = bs.create_post(topic="Kafka rebalancing", slug="kafka-rebalancing", session="s1")
    bs.update_post(bid, research_summary="sum", visual_prompts={"banner_prompt": "b"}, code_snippets=[{"title": "x"}], flags={"scope": scope})
    for s in ("researching", "visuals", "coding"):
        bs.mark_stage_done(bid, s)
    bs.move(bid, "writing")
    gw2 = FakeGateway()
    svc2 = BlogWriterService(Store(tmp_path / "test_blog.db"), llm=gw2, workspace_root=tmp_path / "workspace")   # "restart"
    assert svc2.store.get_post(bid)["status"] == "interrupted"
    await svc2.resume(bid)
    await svc2.wait_post(bid)
    assert svc2.store.get_post(bid)["status"] == "ready"
    assert gw2.kinds() == ["blog_writer", "blog_editor"]      # research, visuals, code were not paid for again


@pytest.mark.asyncio
async def test_resume_only_for_stopped_posts(tmp_path):
    from kai.errors import Conflict

    svc, _, _ = make(tmp_path)
    bid = await svc.start(topic="Raft")
    await svc.wait_post(bid)
    with pytest.raises(Conflict):
        await svc.resume(bid)


@pytest.mark.asyncio
async def test_bad_json_escalates_tier_then_succeeds(tmp_path):
    svc, gw, _ = make(tmp_path, FakeGateway(bad={"blog_research": ("local",)}))
    bid = await svc.start(topic="Raft")
    await svc.wait_post(bid)
    assert svc.store.get_post(bid)["status"] == "ready"
    tiers = [c[1] for c in gw.calls if c[0] == "blog_research"]
    assert tiers[0] == "local" and tiers[-1] == "claude"


@pytest.mark.asyncio
async def test_unusable_stage_fails_the_post_instead_of_shipping_placeholders(tmp_path):
    svc, gw, _ = make(tmp_path, FakeGateway(bad={"blog_visuals": ("local", "claude")}))
    bid = await svc.start(topic="Raft")
    await svc.wait_post(bid)
    post = svc.store.get_post(bid)
    assert post["status"] == "failed" and "visuals" in post["error"]
    assert post["stage_done"] == ["researching"]          # research kept: resume would not repeat it
    assert "blog_writer" not in gw.kinds()


@pytest.mark.asyncio
async def test_budget_stop_is_resumable(tmp_path):
    svc, _, st = make(tmp_path, FakeGateway(tokens=(1_000_000, 1_000_000)))
    st.set_setting("blog.budget_usd", 0.01)
    bid = await svc.start(topic="Raft")
    await svc.wait_post(bid)
    post = svc.store.get_post(bid)
    assert post["status"] == "failed" and "spending limit" in post["error"]
    assert "writing" in post["stage_done"] and "editing" not in post["stage_done"]     # local stages are free; the paid draft hit the cap
    st.set_setting("blog.budget_usd", 50)
    await svc.resume(bid)
    await svc.wait_post(bid)
    assert svc.store.get_post(bid)["status"] == "ready"


@pytest.mark.asyncio
async def test_start_without_session_gets_a_chat_home(tmp_path):
    made = []

    async def make_session(title):
        made.append(title)
        return "sess_new"

    svc, _, _ = make(tmp_path, make_session=make_session)
    quiet = await svc.start(topic="Raft consensus")                          # started from a chat that has no id: no extra chat is invented
    assert svc.store.get_post(quiet)["session"] == "" and not made
    bid = await svc.start(topic="Raft consensus", new_chat=True)
    await svc.wait_post(bid)
    assert svc.store.get_post(bid)["session"] == "sess_new" and made and "Raft" in made[0]


@pytest.mark.asyncio
async def test_explicit_blog_type_wins_and_empty_keeps_the_scoped_one(tmp_path):
    svc, _, _ = make(tmp_path)
    a = await svc.start(topic="Postmortem: our outage when Kafka lagged", blog_type="")
    b = await svc.start(topic="Raft", blog_type="tutorial")
    await svc.wait_post(a)
    await svc.wait_post(b)
    assert svc.store.get_post(a)["blog_type"] == "postmortem"
    assert svc.store.get_post(b)["blog_type"] == "tutorial"


@pytest.mark.asyncio
async def test_on_finish_called_for_failed(tmp_path):
    seen = []
    svc, _, _ = make(tmp_path, FakeGateway(bad={"blog_code": ("local", "claude")}))
    svc.on_finish = lambda row: seen.append(row["status"])
    bid = await svc.start(topic="Raft")
    await svc.wait_post(bid)
    assert seen == ["failed"]


@pytest.mark.asyncio
async def test_revise_rewrites_a_ready_post_and_keeps_it_ready(tmp_path):
    seen = []
    svc, gw, _ = make(tmp_path)
    bid = await svc.start(topic="Kafka cooperative rebalancing")
    await svc.wait_post(bid)
    svc.on_finish = lambda row: seen.append((row["status"], row["error"]))
    gw.calls.clear()
    row = await svc.revise(bid, "make it shorter")
    assert row["status"] == "editing"
    await svc.wait_post(bid)
    post = svc.store.get_post(bid)
    assert post["status"] == "ready" and post["final_markdown"] == REVISED and post["title"].endswith("Short Version")
    assert (svc.workspace_root / "blogs" / post["slug"] / "README.md").read_text(encoding="utf-8") == REVISED
    assert gw.kinds() == ["blog_revise"] and post["flags"]["revisions"] == ["make it shorter"]
    assert seen == [("ready", "")]
    assert post["cost"] > 0


@pytest.mark.asyncio
async def test_only_a_ready_post_can_be_revised(tmp_path):
    from kai.errors import Conflict

    svc, _, _ = make(tmp_path)
    bid = svc.store.create_post(topic="Raft", slug="raft")
    svc.store.move(bid, "failed", error="boom")
    with pytest.raises(Conflict):
        await svc.revise(bid, "make it shorter")


@pytest.mark.asyncio
async def test_a_failed_revision_leaves_the_post_as_it_was(tmp_path):
    seen = []
    svc, gw, _ = make(tmp_path)
    bid = await svc.start(topic="Raft")
    await svc.wait_post(bid)
    before = svc.store.get_post(bid)["final_markdown"]
    gw.bad = {"blog_revise": ("local", "claude")}
    svc.on_finish = lambda row: seen.append((row["status"], bool(row["error"])))
    await svc.revise(bid, "translate it to Latin")
    await svc.wait_post(bid)
    post = svc.store.get_post(bid)
    assert post["status"] == "ready" and post["final_markdown"] == before and "revision" in post["error"].lower()
    assert seen == [("ready", True)]


@pytest.mark.asyncio
async def test_cancelling_a_revision_keeps_the_finished_post(tmp_path):
    svc, gw, _ = make(tmp_path)
    bid = await svc.start(topic="Raft")
    await svc.wait_post(bid)
    gw.gate, gw.entered = asyncio.Event(), asyncio.Event()
    await svc.revise(bid, "make it shorter")
    await gw.entered.wait()
    row = await svc.cancel(bid)
    assert row["status"] == "ready" and row["final_markdown"] == FINAL


TRANSCRIPT = "I'll write this as a markdown file in the project directory. Let me check the current structure first." + chr(10) * 2 + "**Tool: glob**" + chr(10) * 2 + "Input:" + chr(10) + "{}"
REFUSAL = "There is no actual draft content provided, so I cannot polish an article that does not exist. Could you paste it?"


class FlakyGateway(FakeGateway):
    """The writer first answers with a tool-call transcript (what the real model did), then with the article."""

    def __init__(self, first, **kw):
        super().__init__(**kw)
        self.first, self.seen = first, 0

    async def ask(self, kind, prompt, **kw):
        r = await super().ask(kind, prompt, **kw)
        if kind == "blog_writer":
            self.seen += 1
            if self.seen == 1:
                r.text = self.first
        return r


@pytest.mark.asyncio
async def test_a_tool_transcript_is_not_an_article_the_writer_is_asked_again(tmp_path):
    svc, gw, _ = make(tmp_path, FlakyGateway(TRANSCRIPT))
    bid = await svc.start(topic="Raft")
    await svc.wait_post(bid)
    post = svc.store.get_post(bid)
    assert post["status"] == "ready" and "Tool:" not in post["draft_markdown"] and post["draft_markdown"].startswith("# ")
    assert gw.kinds().count("blog_writer") == 2


@pytest.mark.asyncio
async def test_a_writer_that_never_produces_an_article_fails_the_post(tmp_path):
    svc, _, _ = make(tmp_path, FakeGateway(answers={"blog_writer": TRANSCRIPT}))
    bid = await svc.start(topic="Raft")
    await svc.wait_post(bid)
    post = svc.store.get_post(bid)
    assert post["status"] == "failed" and "writing" in post["error"] and post["final_markdown"] == ""


@pytest.mark.asyncio
async def test_an_editor_refusal_ships_the_draft_not_the_refusal(tmp_path):
    svc, _, _ = make(tmp_path, FakeGateway(answers={"blog_editor": REFUSAL}))
    bid = await svc.start(topic="Raft")
    await svc.wait_post(bid)
    post = svc.store.get_post(bid)
    assert post["status"] == "ready" and post["final_markdown"] == DRAFT and "cannot polish" not in post["final_markdown"]
    assert any("editor" in n for n in post["flags"]["notes"])


def test_article_check_strips_chatter_before_the_title():
    from kai.blog.service import _article

    assert _article("Sure, here it is:" + chr(10) * 2 + DRAFT) == DRAFT
    assert _article(BODY) is None and _article("# Title" + chr(10) * 2 + "short") is None


@pytest.mark.asyncio
async def test_links_saved_with_the_idea_are_read_and_given_to_research(tmp_path):
    fetched, prompts_seen = [], []

    def fetch(url):
        fetched.append(url)
        return "AI agents page: tool use loops and memory"

    class Spy(FakeGateway):
        async def ask(self, kind, prompt, **kw):
            if kind == "blog_research":
                prompts_seen.append(prompt)
            return await super().ask(kind, prompt, **kw)

    svc, _, _ = make(tmp_path, Spy(), web_fetch_fn=fetch)
    bid = await svc.start(topic="AI agents", session="s1", sources=["https://example.com/ai-agents-2026?utm=x"])
    await svc.wait_post(bid)
    assert fetched == ["https://example.com/ai-agents-2026?utm=x"]
    assert "tool use loops and memory" in prompts_seen[0] and "Source the author saved" in prompts_seen[0]
    assert svc.store.get_post(bid)["status"] == "ready"


# ---- PR-08: the writer gets every research finding, and the diagrams render ---------------------------------------------

def test_research_digest_keeps_every_finding_not_just_the_summary():
    from kai.blog.service import research_digest
    res = {"summary": "Kafka rebalancing moves partitions.", "sota_facts": ["KIP-848 adds a server-side protocol."],
           "architecture_internals": ["The group coordinator assigns partitions."], "production_pitfalls": ["Long GC pauses trigger rebalances."],
           "benchmarks_or_metrics": ["session.timeout.ms defaults to 45000."], "sources": [{"title": "Apache Kafka docs", "url": "https://kafka.apache.org/documentation"}]}
    d = research_digest(res)
    for needle in ("Kafka rebalancing moves", "KIP-848", "group coordinator", "GC pauses", "45000", "https://kafka.apache.org/documentation"):
        assert needle in d
    assert research_digest({"summary": "only this"}) == "only this"


def test_writer_template_fences_mermaid_so_it_renders():
    from kai import prompts
    t = prompts.load("blog.writer")
    assert "```mermaid\n{hld_mermaid}\n```" in t and "```mermaid\n{sequence_mermaid}\n```" in t
    assert "```{hld_mermaid}" not in t

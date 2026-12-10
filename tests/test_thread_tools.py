"""PTR-22 (THR-4): the `thread_*` tool family, the capture helper the chat shares, and the notes facade that sends legacy writes through the store."""
import pytest

from kai.audit import Audit
from kai.errors import NotFound, Validation
from kai.notes.store import NotesStore
from kai.store import Store
from kai.threads.legacy import LegacyNotes
from kai.threads.store import ThreadStore
from kai.threads.tools import THREAD_TOOLS, capture_text, find_thread, register_thread_tools
from kai.tools_registry import Risk, ToolRegistry
from kai.turnctx import current_session


@pytest.fixture
def env(tmp_path):
    st = Store(tmp_path / "t.db")
    raw = NotesStore(st)
    ts = ThreadStore(st, Audit(st), notes=raw)
    legacy = LegacyNotes(raw, ts)
    reg = ToolRegistry()
    names = register_thread_tools(reg, ts, notes=legacy)
    return st, ts, reg, names, legacy


async def call(reg, name, **kw):
    return await reg.get(name).handler(**kw)


def test_the_family_and_its_risks(env):
    _, _, reg, names, _ = env
    assert tuple(names) == THREAD_TOOLS
    reads = {n for n in names if reg.get(n).risk == Risk.READ}
    assert reads == {"thread_list", "thread_get", "thread_history"}
    assert all(reg.get(n).risk == Risk.WRITE_LOCAL for n in set(names) - reads)
    for old in ("note_add", "note_list", "note_promote_to_task", "goal_create", "goal_list", "goal_add_milestone", "goal_complete_milestone"):
        assert not reg.has(old)


async def test_capture_keeps_the_exact_words_links_and_the_chat(env):
    st, ts, reg, _, _ = env
    tok = current_session.set("chat-7")
    try:
        out = await call(reg, "thread_capture", text="Read Kafka KIP-429 https://kafka.apache.org/kip-429.", tags=["kafka"])
    finally:
        current_session.reset(tok)
    t = ts.get("T-1")
    assert "T-1" in out and t["stage"] == "captured"
    n = ts.note(t["id"])
    assert n["urls"] == ["https://kafka.apache.org/kip-429"] and n["tags"] == ["kafka"] and n["session"] == "chat-7"
    assert ts.threads_of_session("chat-7")[0]["id"] == t["id"]
    assert ts.entries(t["id"])[0]["text"].startswith("Read Kafka KIP-429")


def test_capture_offers_what_it_can_start_and_remembers_the_offer(env):
    _, ts, _, _, _ = env
    reply, meta = capture_text(ts, "Write a technical blog on Kafka rebalancing")
    assert meta["pending"] == "blog" and "Want me to" in reply
    t = ts.get(meta["thread"])
    assert t["pending"] == "blog" and ts.entries(t["id"], kind="offer")
    reply, meta = capture_text(ts, "buy milk")
    assert meta["pending"] == "" and "Want me to" not in reply
    assert capture_text(ts, "")[1] == {}


async def test_capture_with_pursue_makes_a_goal(env):
    _, ts, reg, _, _ = env
    out = await call(reg, "thread_capture", text="Run a marathon", pursue=True, outcome="Finish under 4 hours")
    t = ts.get("T-1")
    assert t["stage"] == "pursued" and "pursuing" in out.lower() and t["facets"]["goal"]


async def test_list_get_and_find_by_title(env):
    _, ts, reg, _, _ = env
    await call(reg, "thread_capture", text="Learn Rust async")
    await call(reg, "thread_capture", text="Rust lifetimes", pursue=True)
    listing = await call(reg, "thread_list", query="rust")
    assert "T-1" in listing and "T-2" in listing and "pursued" in listing
    assert "Rust lifetimes" in await call(reg, "thread_get", thread="T-2")
    assert find_thread(ts, "Learn Rust async")["ref_label"] == "T-1"
    with pytest.raises(Validation, match="several"):
        find_thread(ts, "rust")
    with pytest.raises(NotFound):
        find_thread(ts, "zebra")
    assert await call(reg, "thread_list", query="zebra") == "No threads found matching your criteria."


async def test_update_changes_the_users_text_and_the_timeline_says_so(env):
    _, ts, reg, _, _ = env
    await call(reg, "thread_capture", text="Idea", tags=["a"])
    await call(reg, "thread_update", thread="T-1", title="Better idea", body="more words", add_urls=["https://x.org"], pinned=True, private=True)
    t, n = ts.get("T-1"), ts.note("T-1")
    assert t["title"] == "Better idea" and t["private"] is True and n["body"] == "more words" and n["urls"] == ["https://x.org"] and n["pinned"] == 1
    assert {e["refs"]["field"] for e in ts.entries("T-1", kind="edit")} >= {"title", "private", "body", "urls", "pinned"}


async def test_pursue_sets_up_the_mandate_in_one_call(env):
    _, ts, reg, _, _ = env
    await call(reg, "thread_capture", text="Learn Rust")
    out = await call(reg, "thread_pursue", thread="T-1", outcome="Ship a CLI", why="to build things", autonomy=3, cadence="weekly",
                     done_when=["A CLI ships"], steps=["Read the book", "Write the CLI"])
    m = ts.mandate.get("T-1")
    assert (m["autonomy"], m["cadence"], m["why"]) == (3, "weekly", "to build things") and [s["title"] for s in m["steps"]] == ["Read the book", "Write the CLI"]
    assert m["criteria"][0]["text"] == "A CLI ships" and "Pursuing T-1" in out and ts.get("T-1")["stage"] == "pursued"


async def test_state_changes_follow_the_lifecycle_and_refuse_nonsense(env):
    _, ts, reg, _, _ = env
    await call(reg, "thread_capture", text="Plan the trip")
    assert "parked" in await call(reg, "thread_state", thread="T-1", action="park")
    assert "open" in await call(reg, "thread_state", thread="T-1", action="unpark")
    assert "resolved" in await call(reg, "thread_state", thread="T-1", action="resolve", resolution="done")
    with pytest.raises(Validation):
        await call(reg, "thread_state", thread="T-1", action="explode")
    with pytest.raises(Validation):
        await call(reg, "thread_state", thread="T-1", action="resolve")


async def test_an_unproven_goal_cannot_be_called_done_by_a_tool(env):
    _, ts, reg, _, _ = env
    await call(reg, "thread_capture", text="Ship it", pursue=True)
    ts.mandate.add_criterion("T-1", "Service answers", kind="evidence")
    with pytest.raises(Validation, match="not proven"):
        await call(reg, "thread_state", thread="T-1", action="resolve", resolution="done")


async def test_link_merge_history(env):
    _, ts, reg, _, _ = env
    await call(reg, "thread_capture", text="Rust lifetimes", urls=["https://a.org"])
    await call(reg, "thread_capture", text="Lifetimes again", urls=["https://b.org"])
    assert "Linked T-2" in await call(reg, "thread_link", thread="T-2", kind="thread", ref="T-1")
    assert "Merged T-2 into T-1" in await call(reg, "thread_merge", source="T-2", into="T-1")
    assert ts.get("T-2")["resolution"] == "dropped" and ts.note("T-1")["urls"] == ["https://a.org", "https://b.org"]
    hist = await call(reg, "thread_history", thread="T-1")
    assert "chain ok" in hist and "link" in hist and await call(reg, "thread_history", thread="T-1", kind="capture")


async def test_answering_an_ask(env):
    _, ts, reg, _, _ = env
    await call(reg, "thread_capture", text="Learn Rust", pursue=True)
    with pytest.raises(Validation, match="not waiting"):
        await call(reg, "thread_ask_answer", thread="T-1", answer="x")
    a = ts.mandate.ask("T-1", "Which book?", options=["Rust Book", "Rustlings"])
    assert "Recorded" in await call(reg, "thread_ask_answer", thread="T-1", answer="rustlings")
    assert ts.mandate.get("T-1")["asks"][0]["answer"] == "Rustlings" and a["id"]


async def test_run_starts_a_blog_through_the_thread(env):
    st, ts, reg, _, legacy = env

    class Blog:
        async def start(self, topic, session="", new_chat=False, sources=()):
            self.topic = topic
            return "blog_9"
    blog = Blog()
    reg2 = ToolRegistry()
    register_thread_tools(reg2, ts, notes=legacy, blog_service=blog)
    await call(reg2, "thread_capture", text="Kafka rebalancing deep dive")
    out = await call(reg2, "thread_run", thread="T-1", action="blog")
    assert "blog_9" in out and blog.topic.startswith("Kafka")
    assert ts.note("T-1")["linked_job_id"] == "blog_9" and ts.entries("T-1", kind="link")[0]["refs"]["job"] == "blog_9"
    with pytest.raises(Validation):
        await call(reg2, "thread_run", thread="T-1", action="stock")


# ---- the notes facade ------------------------------------------------------------------------------------------------------------

def test_a_legacy_note_becomes_a_thread(env):
    st, ts, _, _, legacy = env
    nid = legacy.add_note("Buy shoes", body="size 9", urls=["https://s.org"], tags=["errand"], session="c1", pending="study", pinned=1)
    t = ts.find_by_job("") or ts.get(ts.thread_for_note(nid))
    assert t["ref_label"] == "T-1" and ts.note(t["id"])["pinned"] == 1 and ts.entries(t["id"])[0]["text"] == "size 9"
    assert legacy.pending_for_session("c1")["id"] == nid                                     # reads pass through
    assert ts.get(t["id"])["pending"] == "study"


def test_legacy_writes_land_on_the_timeline(env):
    st, ts, _, _, legacy = env
    nid = legacy.add_note("Write blog")
    tid = ts.thread_for_note(nid)
    legacy.set_job_link(nid, "blog_3", "blog")
    legacy.set_google_link(nid, "g1")
    legacy.update_note(nid, title="Write the blog", body="outline first", pinned=1)
    kinds = [e["kind"] for e in ts.entries(tid)]
    assert kinds.count("link") == 2 and "edit" in kinds
    assert ts.get(tid)["title"] == "Write the blog" and ts.note(tid)["body"] == "outline first"
    legacy.set_status(nid, "done")
    assert ts.get(tid)["resolution"] == "done" and legacy.get_note(nid)["status"] == "done"
    legacy.set_status(nid, "open")
    assert ts.get(tid)["state"] == "open"
    legacy.set_status(nid, "archived")
    assert ts.get(tid)["resolution"] == "dropped"
    assert ts.verify(tid)["ok"]


def test_a_finished_job_resolves_its_thread_unless_a_goal_is_unproven(env):
    st, ts, _, _, legacy = env
    a = legacy.add_note("Blog A")
    legacy.set_job_link(a, "blog_a", "blog")
    assert legacy.mark_done_for_job("blog_a") == 1 and ts.get(ts.thread_for_note(a))["resolution"] == "done"
    b = legacy.add_note("Goal B")
    tb = ts.thread_for_note(b)
    ts.transition(tb, "pursue")
    ts.mandate.add_criterion(tb, "proof", kind="evidence")
    legacy.set_job_link(b, "blog_b", "blog")
    assert legacy.mark_done_for_job("blog_b") == 0 and ts.get(tb)["state"] == "open"


def test_deleting_a_legacy_note_erases_the_thread_content(env):
    st, ts, _, _, legacy = env
    nid = legacy.add_note("Secret", body="private words")
    tid = ts.thread_for_note(nid)
    legacy.delete_note(nid)
    assert ts.get(tid)["title"] == "[erased]" and ts.get(tid)["resolution"] == "dropped" and ts.verify(tid)["ok"]


def test_a_note_without_a_thread_still_works(env):
    st, ts, _, _, legacy = env
    nid = legacy._raw.add_note("Orphan")
    legacy.update_note(nid, title="Orphan 2")
    legacy.set_status(nid, "done")
    assert legacy.get_note(nid)["title"] == "Orphan 2" and legacy.get_note(nid)["status"] == "done"

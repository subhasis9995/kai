"""PNT-11 / NT-3: a note taken in a chat stays in that chat - saved with its exact links, Kai offers to act on it, a yes starts the job in the same chat."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from kai.blog.service import BlogWriterService
from kai.chat import ChatEngine
from kai.notes.store import NotesStore
from kai.notes.tools import clean_note_text, is_confirm, is_decline, suggest_action
from kai.store import Store
from kai.threads.legacy import LegacyNotes
from kai.threads.store import ThreadStore
from kai.threads.tools import capture_text

URL = "https://example.com/ai-agents-2026?utm=x"


def test_the_trigger_words_are_not_part_of_the_note():
    assert clean_note_text("take a note: I need to write a blog on AI") == "I need to write a blog on AI"
    assert clean_note_text("Please save a note that read KIP-429") == "read KIP-429"
    assert clean_note_text("remember to read this https://x.y") == "remember to read this https://x.y"


@pytest.mark.parametrize("text,kind", [("I need to write a blog on AI", "blog"), ("write a technical blog about Raft", "blog"), ("I want to study linear algebra", "study"),
                                       ("learn Rust ownership", "study"), ("buy milk", ""), ("read this later", "")])
def test_suggest_action(text, kind):
    assert suggest_action(text) == kind


def test_yes_and_no_words():
    for t in ("yes", "Yes please", "go ahead", "ok", "do it", "start", "haan", "হ্যাঁ"):
        assert is_confirm(t) and not is_decline(t)
    for t in ("no", "not now", "skip", "no thanks", "না"):
        assert is_decline(t) and not is_confirm(t)
    for t in ("yes I also want a podcast about it and a long essay", "what is a blog"):
        assert not is_confirm(t)


def test_a_note_keeps_its_exact_links_its_chat_and_the_offered_action(tmp_path):
    st = Store(tmp_path / "n.db")
    notes = NotesStore(st)
    ts = ThreadStore(st, notes=notes)
    reply, meta = capture_text(ts, f"I need to write a blog on AI agents {URL}", session="s1")
    n = notes.get_note(meta["note_id"])
    assert n["urls"] == [URL] and n["session"] == "s1" and ts.get(meta["thread"])["pending"] == "blog" and n["source"] == "chat"
    assert "blog" in reply.lower() and "yes" in reply.lower() and "threads" in reply.lower() and meta["pending"] == "blog"
    assert n["kind"] == "blog" and n["status"] == "open"
    reply2, meta2 = capture_text(ts, "buy milk", session="s1")
    assert ts.get(meta2["thread"])["pending"] == "" and "yes" not in reply2.lower()


# ---- the chat engine end to end (fake model, real notes + blog services) --------------------------------------------------

class GW:
    async def ask(self, kind, prompt, *, tier=None, ref="", feature="", cache=False, fallback=None):
        return SimpleNamespace(text="{}", tier="local", in_tokens=1, out_tokens=1)


@pytest.fixture
def chat(tmp_path):
    from tests.test_chat_tasks import LLM

    st = Store(tmp_path / "c.db")
    e = ChatEngine(st, LLM(), lambda q: [])
    e.threads = ThreadStore(st)
    e.notes = LegacyNotes(NotesStore(st), e.threads)
    e.blog = BlogWriterService(st, llm=GW(), workspace_root=tmp_path / "w", make_session=st.create_session)
    return st, e


def last(st, sid):
    return [m for m in st.get_chat(sid) if m["role"] == "assistant"][-1]


def test_a_note_in_a_chat_is_saved_with_the_chat_and_the_offer_then_yes_starts_the_blog_in_the_same_chat(chat):
    st, e = chat
    sid = st.create_session()
    n_chats = len(st.list_sessions())
    e.handle(f"take a note: I need to write a blog on AI agents {URL}", sid)
    note = e.notes.list_notes()[0]
    assert note["urls"] == [URL] and note["session"] == sid and note["pending"] == "blog"
    assert "yes" in last(st, sid)["content"].lower()
    assert e.blog.list() == []                                          # nothing starts without the user's yes
    e.handle("yes", sid)
    [post] = e.blog.list()
    assert post["session"] == sid                                       # same chat, no second one
    reply = last(st, sid)
    assert reply["meta"]["work"] == {"source": "blog", "id": post["id"]}   # the stage checklist shows here
    note = e.notes.get_note(note["id"])
    assert note["linked_job_id"] == post["id"] and note["linked_job_kind"] == "blog" and note["pending"] == ""
    assert URL in post["topic"] or URL in str(post["flags"])            # the saved link goes to research
    assert len(st.list_sessions()) == n_chats
    e.handle("yes", sid)                                                # a second yes does not start a second job
    assert len(e.blog.list()) == 1


def test_no_keeps_the_note_and_starts_nothing(chat):
    st, e = chat
    sid = st.create_session()
    e.handle("take a note: I need to write a blog on AI agents", sid)
    e.handle("no thanks", sid)
    assert e.blog.list() == [] and e.notes.list_notes()[0]["pending"] == ""
    assert "pending" in last(st, sid)["content"].lower() and "notes" in last(st, sid)["content"].lower()
    assert e.notes.list_notes()[0]["status"] == "open"


def test_auto_start_setting_skips_the_question(chat):
    st, e = chat
    st.set_setting("notes.auto_start", True)
    sid = st.create_session()
    e.handle("take a note: I need to write a blog on AI agents", sid)
    [post] = e.blog.list()
    assert post["session"] == sid and last(st, sid)["meta"]["work"]["id"] == post["id"]


def test_a_yes_in_a_chat_with_no_waiting_note_is_just_a_message(chat):
    st, e = chat
    sid = st.create_session()
    e.handle("yes", sid)
    assert e.blog.list() == [] and e.notes.list_notes() == []


def test_not_today_do_it_tomorrow_sets_the_day_and_keeps_the_note_pending(chat):
    import datetime

    st, e = chat
    sid = st.create_session()
    e.handle("take a note: I need to write a blog on AI agents", sid)
    e.handle("not today, do it tomorrow", sid)
    n = e.notes.list_notes()[0]
    assert n["status"] == "open" and n["do_on"] == (datetime.date.today() + datetime.timedelta(days=1)).isoformat()
    assert n["do_on"] in last(st, sid)["content"]
    assert e.blog.list() == []


def test_a_stock_note_is_offered_and_a_yes_hands_it_to_the_brain_in_the_same_chat(chat):
    st, e = chat
    sid = st.create_session()
    e.handle("take a note: look at Infosys stock before results", sid)
    n = e.notes.list_notes()[0]
    assert n["kind"] == "stock" and n["pending"] == "stock" and "look into that stock" in last(st, sid)["content"]
    e.handle("yes", sid)
    n = e.notes.get_note(n["id"])
    assert n["status"] == "in_progress" and n["session"] == sid and n["pending"] == ""
    texts = [m["content"] for m in st.get_chat(sid) if m["role"] == "assistant"]
    assert any("Starting on your note" in t for t in texts) and len(texts) >= 3          # the brain then answered the note itself
    assert len(st.list_sessions()) == 1

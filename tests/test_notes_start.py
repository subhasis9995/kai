"""PNT-13 / NT-5: Start on a pending note - in its own chat, idempotent, any kind of note."""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from kai.errors import Validation
from kai.notes.actions import start_note
from kai.notes.store import NotesStore
from kai.store import Store


@pytest.fixture
def ns(tmp_path):
    return NotesStore(Store(tmp_path / "s.db"))


def deps(**over):
    blog = MagicMock()
    blog.start = AsyncMock(return_value="blog_1")
    study = MagicMock()
    study.start = AsyncMock(return_value={"id": "study_1"})
    made, turns, said = [], [], []

    async def make_session(title):
        made.append(title)
        return "chat_new"

    return dict(blog_service=blog, study_service=study, make_session=make_session, start_turn=lambda sid, text: turns.append((sid, text)),
                announce=lambda sid, text, meta: said.append((sid, text, meta)), **over), made, turns, said, blog


@pytest.mark.asyncio
async def test_a_note_taken_in_a_chat_starts_its_blog_in_that_chat(ns):
    kw, made, turns, said, blog = deps()
    nid = ns.add_note(title="write a blog on AI agents", urls=["https://x.y/a"], session="chat_old", pending="blog")
    res = await start_note(ns, nid, **kw)
    assert res["session"] == "chat_old" and res["started"] and not made             # no second chat
    assert blog.start.call_args.kwargs["session"] == "chat_old" and blog.start.call_args.kwargs["sources"] == ["https://x.y/a"]
    n = ns.get_note(nid)
    assert (n["status"], n["linked_job_id"], n["pending"]) == ("in_progress", "blog_1", "")
    [(sid, text, meta)] = said
    assert sid == "chat_old" and meta["work"] == {"source": "blog", "id": "blog_1"} and not turns


@pytest.mark.asyncio
async def test_a_note_made_on_the_notes_page_gets_a_new_chat(ns):
    kw, made, turns, said, blog = deps()
    nid = ns.add_note(title="I want to study linear algebra")
    res = await start_note(ns, nid, **kw)
    assert res["session"] == "chat_new" and made and "linear algebra" in made[0]
    assert ns.get_note(nid)["session"] == "chat_new" and ns.get_note(nid)["linked_job_kind"] == "study"
    assert said[0][2]["study_course"] == "study_1"


@pytest.mark.asyncio
async def test_other_kinds_become_the_first_message_of_a_normal_turn(ns):
    kw, made, turns, said, blog = deps()
    nid = ns.add_note(title="look at Infosys stock before results", urls=["https://nse.in/infy"])
    res = await start_note(ns, nid, **kw)
    assert res["session"] == "chat_new" and ns.get_note(nid)["status"] == "in_progress"
    [(sid, text)] = turns
    assert sid == "chat_new" and "Infosys stock" in text and "https://nse.in/infy" in text
    assert not said and blog.start.call_count == 0


@pytest.mark.asyncio
async def test_starting_twice_does_not_start_a_second_job(ns):
    kw, made, turns, said, blog = deps()
    nid = ns.add_note(title="write a blog on Go", session="c1")
    await start_note(ns, nid, **kw)
    again = await start_note(ns, nid, job_status=lambda jid: "running", **kw)
    assert again["started"] is False and again["session"] == "c1" and blog.start.call_count == 1
    stopped = await start_note(ns, nid, job_status=lambda jid: "failed", **kw)       # a failed job can be started again
    assert stopped["started"] is True and blog.start.call_count == 2


@pytest.mark.asyncio
async def test_missing_pieces_are_reported_not_swallowed(ns):
    nid = ns.add_note(title="look at Infosys stock")
    with pytest.raises(Validation):
        await start_note(ns, nid, make_session=None)
    ns2 = ns.add_note(title="x", session="c")
    with pytest.raises(Validation):
        await start_note(ns, ns2, make_session=None, start_turn=None)


@pytest.mark.asyncio
async def test_a_finished_job_completes_its_note_after_delivery(ns):
    from kai.notes.actions import completing

    nid = ns.add_note(title="write a blog on Go")
    ns.set_job_link(nid, "blog_1", "blog")
    order = []

    async def deliver(row):
        order.append("delivered")

    run = completing(ns, deliver)
    await run({"id": "blog_1", "status": "failed"})
    assert ns.get_note(nid)["status"] == "in_progress"                 # a failed job leaves the note in progress
    await run({"id": "blog_1", "status": "ready"})
    assert ns.get_note(nid)["status"] == "done" and order == ["delivered", "delivered"]

    async def broken(row):
        raise RuntimeError("chat gone")

    n2 = ns.add_note(title="b")
    ns.set_job_link(n2, "study_1", "study")
    with pytest.raises(RuntimeError):
        await completing(ns, broken)({"id": "study_1", "status": "done"})
    assert ns.get_note(n2)["status"] == "done"                         # delivery trouble does not hide the result

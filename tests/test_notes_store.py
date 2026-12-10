"""PNT-01 / NT-1: NotesStore schema, roundtrip, updates, tags, and queries."""

import pytest

from kai.errors import NotFound, Validation
from kai.notes.store import NotesStore
from kai.store import Store


def make(tmp_path):
    st = Store(tmp_path / "n.db")
    return NotesStore(st), st


def test_add_and_get_note(tmp_path):
    ns, _ = make(tmp_path)
    nid = ns.add_note(
        title="Check Kafka cooperative rebalancing",
        body="Must read KIP-429 and verify partition assignment strategy.",
        urls=["https://cwiki.apache.org/confluence/display/KAFKA/KIP-429"],
        tags=["kafka", "architecture"],
        source="voice",
    )
    assert nid.startswith("note_")
    note = ns.get_note(nid)
    assert note["title"] == "Check Kafka cooperative rebalancing"
    assert "KIP-429" in note["body"]
    assert note["urls"] == ["https://cwiki.apache.org/confluence/display/KAFKA/KIP-429"]
    assert note["tags"] == ["kafka", "architecture"]
    assert note["source"] == "voice"
    assert note["pinned"] == 0
    assert note["google_task_id"] == ""


def test_update_and_pin_note(tmp_path):
    ns, _ = make(tmp_path)
    nid = ns.add_note(title="Quick Idea", body="Explore WebAssembly.")
    ns.update_note(nid, title="WebAssembly Runtimes", pinned=1, tags=["wasm"])
    note = ns.get_note(nid)
    assert note["title"] == "WebAssembly Runtimes"
    assert note["pinned"] == 1
    assert note["tags"] == ["wasm"]


def test_list_and_filter_notes(tmp_path):
    ns, _ = make(tmp_path)
    ns.add_note("Note 1", tags=["work"])
    ns.add_note("Note 2", tags=["personal"])
    ns.add_note("Note 3", tags=["work", "important"])

    all_notes = ns.list_notes()
    assert len(all_notes) == 3

    work_notes = ns.list_notes(tag="work")
    assert len(work_notes) == 2

    search_notes = ns.list_notes(query="Note 2")
    assert len(search_notes) == 1
    assert search_notes[0]["title"] == "Note 2"


def test_delete_note(tmp_path):
    ns, _ = make(tmp_path)
    nid = ns.add_note("To be deleted")
    ns.delete_note(nid)
    with pytest.raises(NotFound):
        ns.get_note(nid)


def test_missing_title_raises_validation(tmp_path):
    ns, _ = make(tmp_path)
    with pytest.raises(Validation):
        ns.add_note("   ")


def _store(tmp_path):
    return NotesStore(Store(tmp_path / "s.db"))


def test_a_new_note_is_open_and_classified(tmp_path):
    ns = _store(tmp_path)
    nid = ns.add_note(title="I need to write a blog on AI agents")
    n = ns.get_note(nid)
    assert (n["status"], n["kind"], n["do_on"], n["done_at"]) == ("open", "blog", "", "")
    assert ns.get_note(ns.add_note(title="buy milk"))["kind"] == "other"


def test_status_flow_and_done_timestamp(tmp_path):
    ns = _store(tmp_path)
    nid = ns.add_note(title="x")
    ns.set_session(nid, "chat1")
    assert ns.get_note(nid)["status"] == "in_progress" and ns.get_note(nid)["session"] == "chat1"
    ns.set_status(nid, "done")
    assert ns.get_note(nid)["status"] == "done" and ns.get_note(nid)["done_at"]
    ns.set_status(nid, "open")
    assert ns.get_note(nid)["done_at"] == ""
    with pytest.raises(Validation):
        ns.set_status(nid, "bogus")


def test_a_job_link_puts_the_note_in_progress_and_the_job_finishing_completes_it(tmp_path):
    ns = _store(tmp_path)
    a, b = ns.add_note(title="a"), ns.add_note(title="b")
    ns.set_job_link(a, "blog_1", "blog")
    assert ns.get_note(a)["status"] == "in_progress" and ns.get_note(b)["status"] == "open"
    assert ns.mark_done_for_job("blog_1") == 1 and ns.get_note(a)["status"] == "done"
    assert ns.mark_done_for_job("blog_1") == 0 and ns.mark_done_for_job("") == 0         # nothing left to finish


def test_filters_counts_and_due(tmp_path):
    ns = _store(tmp_path)
    o = ns.add_note(title="write a blog on Go", do_on="2026-10-12")
    p = ns.add_note(title="look at Infosys stock")
    d = ns.add_note(title="old thing")
    ns.set_status(d, "done")
    z = ns.add_note(title="gone")
    ns.set_status(z, "archived")
    assert {n["id"] for n in ns.list_notes(status="open")} == {o, p}
    assert [n["id"] for n in ns.list_notes(kind="stock")] == [p]
    assert {n["id"] for n in ns.list_notes()} == {o, p, d}                       # "all" hides archived
    assert [n["id"] for n in ns.list_notes(due="2026-10-12")] == [o] and ns.list_notes(due="2026-10-11") == []
    assert ns.counts(today="2026-10-12") == {"open": 2, "in_progress": 0, "done": 1, "archived": 1, "due": 1}


def test_notes_from_before_statuses_get_a_status_and_a_kind(tmp_path):
    st = Store(tmp_path / "old.db")
    st.conn.executescript("""create table note(id text primary key, title text not null, body text not null default '', urls text not null default '[]',
        tags text not null default '[]', source text not null default 'chat', pinned integer not null default 0, google_task_id text not null default '',
        linked_job_id text not null default '', linked_job_kind text not null default '', created_at text not null, updated_at text not null);
        insert into note(id,title,linked_job_id,created_at,updated_at) values('n1','write a blog on Go','blog_9','t','t');
        insert into note(id,title,created_at,updated_at) values('n2','study Rust','t','t');""")
    ns = NotesStore(st)
    assert ns.get_note("n1")["status"] == "in_progress" and ns.get_note("n1")["kind"] == "blog"
    assert ns.get_note("n2")["status"] == "open" and ns.get_note("n2")["kind"] == "study"


def test_reconcile_completes_notes_whose_job_already_finished(tmp_path):
    from kai.blog.store import BlogStore

    st = Store(tmp_path / "r.db")
    ns, bs = NotesStore(st), BlogStore(st)
    done_blog, running_blog = bs.create_post(topic="a", slug="a"), bs.create_post(topic="b", slug="b")
    bs.move(done_blog, "ready")
    bs.move(running_blog, "writing")
    a, b = ns.add_note(title="a"), ns.add_note(title="b")
    ns.set_job_link(a, done_blog, "blog")
    ns.set_job_link(b, running_blog, "blog")
    assert ns.reconcile() == 1
    assert ns.get_note(a)["status"] == "done" and ns.get_note(b)["status"] == "in_progress"
    assert ns.reconcile() == 0

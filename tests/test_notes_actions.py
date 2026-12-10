"""PNT-04 / NT-3: Tests for action triggers converting notes to autonomous agent runs (blog, study)."""

from unittest.mock import AsyncMock, MagicMock

import pytest

from kai.notes.actions import trigger_note_action
from kai.notes.store import NotesStore
from kai.store import Store


@pytest.fixture
def notes_store(tmp_path):
    st = Store(tmp_path / "n_act.db")
    return NotesStore(st)


@pytest.mark.asyncio
async def test_trigger_note_to_blog(notes_store):
    nid = notes_store.add_note(title="Kafka cooperative sticky assignor", body="Deep dive into KIP-429 and consumer rebalance performance")

    fake_blog_service = MagicMock()
    fake_blog_service.start = AsyncMock(return_value="blog_123")

    res = await trigger_note_action(notes_store=notes_store, note_id=nid, action="blog", blog_service=fake_blog_service)

    assert "Started technical blog" in res
    assert "blog_123" in res
    fake_blog_service.start.assert_called_once()
    note = notes_store.get_note(nid)
    assert note["linked_job_id"] == "blog_123"
    assert note["linked_job_kind"] == "blog"


@pytest.mark.asyncio
async def test_trigger_note_to_study(notes_store):
    nid = notes_store.add_note(title="Kubernetes networking and CNI plugins", body="Study Flannel, Calico, and Cilium eBPF")

    fake_study_service = MagicMock()
    fake_study_service.start = AsyncMock(return_value={"id": "study_456", "outcome": "started"})

    res = await trigger_note_action(notes_store=notes_store, note_id=nid, action="study", study_service=fake_study_service)

    assert "Started study course" in res
    assert "study_456" in res
    fake_study_service.start.assert_called_once()
    note = notes_store.get_note(nid)
    assert note["linked_job_id"] == "study_456"
    assert note["linked_job_kind"] == "study"


@pytest.mark.asyncio
async def test_study_from_a_note_gets_a_chat_to_be_delivered_to(notes_store):
    nid = notes_store.add_note(title="Kubernetes CNI")
    study = MagicMock()
    study.start = AsyncMock(return_value={"id": "study_1"})
    made = []

    async def make_session(title):
        made.append(title)
        return "sess_9"

    await trigger_note_action(notes_store=notes_store, note_id=nid, action="study", study_service=study, make_session=make_session)
    assert study.start.call_args.kwargs["session"] == "sess_9" and made and "Kubernetes" in made[0]


@pytest.mark.asyncio
async def test_a_note_with_a_running_job_does_not_start_a_second_one(notes_store):
    nid = notes_store.add_note(title="Kafka")
    blog = MagicMock()
    blog.start = AsyncMock(return_value="blog_1")
    await trigger_note_action(notes_store=notes_store, note_id=nid, action="blog", blog_service=blog)
    res = await trigger_note_action(notes_store=notes_store, note_id=nid, action="blog", blog_service=blog, job_status=lambda jid: "running")
    assert "already running" in res.lower() and "blog_1" in res
    assert blog.start.call_count == 1
    await trigger_note_action(notes_store=notes_store, note_id=nid, action="blog", blog_service=blog, job_status=lambda jid: "failed")   # a stopped job may be started again
    assert blog.start.call_count == 2

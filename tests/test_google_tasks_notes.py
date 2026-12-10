"""PNT-02 / NT-2: Tests for Google Tasks provider notes support and note syncing."""

from unittest.mock import AsyncMock, MagicMock

import pytest

from kai.google.tasks import TasksProvider, sync_note_google
from kai.notes.store import NotesStore
from kai.store import Store


class FakeAuth:
    def __init__(self):
        self.ep = MagicMock(tasks="https://tasks.googleapis.com/tasks/v1")

    def has_scope(self, scope):
        return True

    def account_id(self):
        return "user@gmail.com"


@pytest.mark.asyncio
async def test_tasks_provider_creates_and_updates_with_notes():
    auth = FakeAuth()
    prov = TasksProvider(auth)
    prov.c = MagicMock()
    prov.c.request = AsyncMock(return_value={"id": "gtask_1", "title": "Read KIP-429", "notes": "Important Kafka spec", "updated": "2026-10-09T12:00:00Z"})

    # create_remote with notes
    res = await prov.create_remote("Read KIP-429", notes="Important Kafka spec")
    assert res["id"] == "gtask_1"
    assert res["notes"] == "Important Kafka spec"
    assert prov.c.request.call_args[1]["json"]["notes"] == "Important Kafka spec"

    # update_remote with notes
    await prov.update_remote("gtask_1", notes="Updated notes")
    assert prov.c.request.call_args[1]["json"]["notes"] == "Updated notes"


@pytest.mark.asyncio
async def test_sync_note_google(tmp_path):
    st = Store(tmp_path / "n.db")
    ns = NotesStore(st)
    nid = ns.add_note("Meeting Highlights", body="Discussion on architecture.")

    auth = FakeAuth()
    prov = TasksProvider(auth)
    prov.list_remote = AsyncMock(return_value=[])
    prov.create_remote = AsyncMock(
        return_value={
            "id": "gtask_new",
            "title": "Meeting Highlights",
            "notes": "Discussion on architecture.",
            "updated": "2026-10-09T12:00:00Z",
            "due": "",
            "status": "needsAction",
        }
    )

    summary = await sync_note_google(ns, prov)
    assert summary["created_remote"] == 1
    updated_note = ns.get_note(nid)
    assert updated_note["google_task_id"] == "gtask_new"

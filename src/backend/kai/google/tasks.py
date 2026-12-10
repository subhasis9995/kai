"""Google Tasks adapter and two-way sync with the local to-do list (C-U5).

`TasksProvider` mirrors `calendar.py`'s shape: a thin, scope-gated wrapper around `GoogleClient` for the user's
default Google Tasks list (`@default` - Tasks has no separate "primary" concept the way Calendar does, and this
connector does not manage multiple lists).

`sync_todo_google` is the two-way sync pass: local `todo` rows are matched to Google Tasks via the `google_task_id`
column (`automation/todo.py`, PC-39 + this task's additive migration). An item missing on one side is created on
the other and linked. An item that exists on both sides but has diverged is resolved last-write-wins by comparing
`todo.updated_at` to the Google Task's own `updated` timestamp - whichever is newer overwrites the other side. BOTH
versions are written to the audit trail before the loser is discarded (A-X3): a conflict is never silently lossy
even though only the winner survives in the live table/list.
"""

import datetime as dt
import logging

from ..errors import AuthRequired
from ..xcall import xcall
from .client import GoogleClient

log = logging.getLogger("kai.google.tasks")


def _task(t: dict) -> dict:
    return {
        "id": t["id"],
        "title": t.get("title", ""),
        "notes": t.get("notes", ""),
        "due": t.get("due", "") or "",
        "done": t.get("status") == "completed",
        "updated": t.get("updated", ""),
        "deleted": bool(t.get("deleted", False)),
    }


def _parse(ts: str | None) -> dt.datetime:
    """Best-effort RFC3339/ISO-8601 parse for the last-write-wins comparison. An empty or unparseable timestamp
    sorts as the oldest possible value, so a side with no marker never wins over one that has one."""
    if not ts:
        return dt.datetime.min.replace(tzinfo=dt.UTC)
    try:
        d = dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return dt.datetime.min.replace(tzinfo=dt.UTC)
    return d if d.tzinfo else d.replace(tzinfo=dt.UTC)


def _differs(local_row: dict, remote_task: dict) -> bool:
    return (
        (local_row.get("title") or "") != (remote_task.get("title") or "")
        or (local_row.get("due") or "") != (remote_task.get("due") or "")
        or bool(local_row.get("done")) != bool(remote_task.get("done"))
    )


def _record(audit, winner: str, local_row: dict, remote_task: dict) -> None:
    """Writes BOTH the kept and the discarded version to the audit trail before an overwrite (spec C-U5 /
    A-X3): meta is flattened (not nested) because `Audit._clean` only keeps top-level scalar values."""
    if audit is None:
        return
    audit.record(
        "system",
        "todo.google_sync.conflict",
        str(local_row["id"]),
        meta={
            "winner": winner,
            "local_title": (local_row.get("title") or "")[:40],
            "local_due": (local_row.get("due") or "")[:40],
            "local_done": bool(local_row.get("done")),
            "remote_title": (remote_task.get("title") or "")[:40],
            "remote_due": (remote_task.get("due") or "")[:40],
            "remote_done": bool(remote_task.get("done")),
        },
    )


class TasksProvider:
    """Google Tasks adapter (A-GO3-style), scoped to the default task list."""

    name = "gtasks"
    LIST = "@default"

    def __init__(self, auth):
        self.auth = auth
        self.c = GoogleClient(auth)
        self.base = auth.ep.tasks

    def _need(self, scope="tasks"):
        if not self.auth.has_scope(scope):
            raise AuthRequired("Google Tasks permission is missing", f"Turn on '{scope}' in Settings > Connectors > Google")

    def account_id(self) -> str:
        return self.auth.account_id()

    async def list_remote(self) -> list[dict]:
        self._need()
        r = await self.c.request("GET", f"{self.base}/lists/{self.LIST}/tasks", params={"showCompleted": "true", "showHidden": "true", "maxResults": 100})
        return [_task(t) for t in r.get("items", []) if not t.get("deleted")]

    async def create_remote(self, title: str, due: str | None = None, notes: str | None = None) -> dict:
        self._need()
        body = {"title": title}
        if due:
            body["due"] = due
        if notes:
            body["notes"] = notes
        return _task(await self.c.request("POST", f"{self.base}/lists/{self.LIST}/tasks", json=body))

    async def update_remote(self, google_task_id: str, **fields) -> dict:
        self._need()
        body = {}
        if "title" in fields:
            body["title"] = fields["title"]
        if "due" in fields:
            body["due"] = fields["due"] or ""
        if "notes" in fields:
            body["notes"] = fields["notes"] or ""
        if "done" in fields:
            body["status"] = "completed" if fields["done"] else "needsAction"
        return _task(await self.c.request("PATCH", f"{self.base}/lists/{self.LIST}/tasks/{google_task_id}", json=body))

    async def delete_remote(self, google_task_id: str) -> None:
        self._need()
        await self.c.request("DELETE", f"{self.base}/lists/{self.LIST}/tasks/{google_task_id}", raw=True)


async def sync_todo_google(todo, tasks: "TasksProvider", audit=None) -> dict:
    """One sync pass. Returns a summary usable both for tests and for a "Sync now" UI toast."""
    summary = {"created_local": 0, "created_remote": 0, "updated_local": 0, "updated_remote": 0, "conflicts": 0}
    remote = {t["id"]: t for t in await xcall(tasks.list_remote)}
    local = await xcall(todo.list)
    linked_remote_ids: set[str] = set()

    for row in local:
        gid = row.get("google_task_id") or ""
        rtask = remote.get(gid) if gid else None
        if rtask is None:
            if gid:
                log.info("linked Google Task %s for todo %s is gone; recreating it", gid, row["id"])
            created = await xcall(tasks.create_remote, row["title"], row["due"] or None)
            await xcall(todo.set_google_link, row["id"], created["id"], created["updated"])
            summary["created_remote"] += 1
            continue
        linked_remote_ids.add(gid)
        if not _differs(row, rtask):
            if row.get("updated_at") != rtask["updated"]:  # keep the markers aligned even with no content change
                await xcall(todo.set_google_link, row["id"], gid, rtask["updated"])
            continue
        summary["conflicts"] += 1
        if _parse(row.get("updated_at")) >= _parse(rtask["updated"]):
            _record(audit, "local", row, rtask)
            pushed = await xcall(tasks.update_remote, gid, title=row["title"], due=row["due"], done=row["done"])
            await xcall(todo.set_google_link, row["id"], gid, pushed["updated"])
            summary["updated_remote"] += 1
        else:
            _record(audit, "remote", row, rtask)
            await xcall(todo.apply_remote, row["id"], rtask["title"], rtask["due"], rtask["done"], rtask["updated"])
            summary["updated_local"] += 1

    for gid, rtask in remote.items():
        if gid in linked_remote_ids:
            continue
        created = await xcall(todo.add, rtask["title"], rtask["due"] or "", "google")
        await xcall(todo.set_google_link, created["id"], gid, rtask["updated"])
        summary["created_local"] += 1
    return summary


async def sync_note_google(note_store, tasks: "TasksProvider", audit=None) -> dict:
    """Sync pass for local notes into Google Tasks."""
    summary = {"created_remote": 0, "updated_remote": 0}
    remote = {t["id"]: t for t in await xcall(tasks.list_remote)}
    local_notes = await xcall(note_store.list_notes)

    for note in local_notes:
        gid = note.get("google_task_id") or ""
        rtask = remote.get(gid) if gid else None
        if rtask is None:
            created = await xcall(tasks.create_remote, note["title"], notes=note.get("body") or None)
            await xcall(note_store.set_google_link, note["id"], created["id"])
            summary["created_remote"] += 1
        else:
            if rtask.get("title") != note.get("title") or rtask.get("notes") != (note.get("body") or ""):
                await xcall(tasks.update_remote, gid, title=note["title"], notes=note.get("body") or "")
                summary["updated_remote"] += 1
    return summary

"""PTR-01 (THR-8): contract freeze for goals and notes before the Thread migration (ADR-022, SPEC-threads).

Everything the migration must keep working is pinned here: table columns, API routes, chat entry points, the goals brief text and the
note status machine. A change that breaks one of these is not forbidden, but it must be deliberate: update the test in the same
change and say why in `docs/tasks/PROGRESS.md`. The more detailed behaviour tests (test_goal_*, test_notes_*, test_chat_goal_commands,
test_context_goals_notes, test_google_tasks_notes, test_search_all_kinds) stay as they are and remain the regression net."""
import datetime as dt
from types import SimpleNamespace

import pytest

from kai.audit import Audit
from kai.automation.goals import Goals
from kai.automation.service import make_automation_api
from kai.automation.todo import Todo
from kai.goal_tracker import GoalTracker
from kai.notes.api import make_notes_api
from kai.notes.store import NotesStore
from kai.onebrain.catalog import CARDS
from kai.onebrain.context import ORDER
from kai.onebrain.request import SLASH, parse_hints
from kai.store import Store

TODAY = dt.date(2026, 9, 26)


@pytest.fixture
def st(tmp_path):
    return Store(tmp_path / "base.db")


def _cols(st, table):
    return {r["name"] for r in st.conn.execute(f"pragma table_info({table})").fetchall()}


def _routes(router):
    return {(m, r.path) for r in router.routes for m in getattr(r, "methods", ())}


# ---- data ---------------------------------------------------------------------------------------------------------------

def test_goal_and_note_tables_keep_their_columns(st):
    GoalTracker(st)
    Goals(st)
    NotesStore(st)
    assert {"id", "title", "description", "status", "progress", "created_at", "updated_at", "target_date", "outcome"} <= _cols(st, "goal")
    assert {"id", "goal_id", "title", "due", "status", "done_at", "ord"} <= _cols(st, "goal_milestone")
    assert {"goal_id", "kind", "ref"} <= _cols(st, "goal_link")
    assert {"id", "title", "body", "urls", "tags", "source", "pinned", "google_task_id", "linked_job_id", "linked_job_kind", "session",
            "pending", "kind", "do_on", "done_at", "status", "created_at", "updated_at"} <= _cols(st, "note")
    assert "goal_id" in _cols(st, "todo") or Todo(st) is not None and "goal_id" in _cols(st, "todo")


def test_note_status_machine_is_frozen(st):
    ns = NotesStore(st)
    nid = ns.add_note("Read KIP-429", "cooperative rebalancing", urls=["https://kafka.apache.org"], tags=["kafka"])
    assert ns.get_note(nid)["status"] == "open"
    ns.set_job_link(nid, "job_1", "study")                       # a job starts -> in progress
    assert ns.get_note(nid)["status"] == "in_progress"
    ns.update_note(nid, status="done")
    assert [n["id"] for n in ns.list_notes(status="done")] == [nid]
    ns.update_note(nid, status="archived")
    assert ns.list_notes() == []                                 # "all" hides archived
    assert [n["id"] for n in ns.list_notes(status="archived")] == [nid]


def test_goal_links_accept_every_current_kind(st):
    g = Goals(st).create("Run a 10k")
    goals = Goals(st)
    nid = NotesStore(st).add_note("Buy shoes")
    for kind, ref in (("task", "1"), ("watch", "2"), ("idea", "3"), ("routine", "4"), ("document", "5"), ("note", nid)):
        goals.link(g["id"], kind, ref)
    assert {(x["kind"], x["ref"]) for x in goals.get(g["id"])["links"]} == {
        ("task", "1"), ("watch", "2"), ("idea", "3"), ("routine", "4"), ("document", "5"), ("note", nid)}


def test_goal_creation_rules_are_frozen(st):
    goals = Goals(st, GoalTracker(st), Audit(st), today=lambda: TODAY)
    g = goals.create("Run a 10k", outcome="under an hour", target_date="2026-12-31", milestones=["Run 3k", {"title": "Run 5k", "due": "2026-11-01"}])
    assert g["status"] == "active" and g["days_left"] == (dt.date(2026, 12, 31) - TODAY).days
    assert [m["title"] for m in g["milestones"]] == ["Run 3k", "Run 5k"]
    goals.add_milestone(g["id"], "Race", due="2027-01-01")              # PTR-20 (THR-2): the "milestone not after the goal date" rule is gone
    assert len(goals.get(g["id"])["milestones"]) == 3


def test_goal_api_routes_are_frozen(st):
    have = _routes(make_automation_api(SimpleNamespace(goals=Goals(st), todo=Todo(st))))
    for want in (("GET", "/api/goals"), ("POST", "/api/goals"), ("GET", "/api/goals/{gid}"), ("PUT", "/api/goals/{gid}"),
                 ("PUT", "/api/goals/{gid}/status"), ("POST", "/api/goals/{gid}/milestones"), ("PUT", "/api/milestones/{mid}"),
                 ("GET", "/api/goals/{gid}/links"), ("POST", "/api/goals/{gid}/discuss"), ("POST", "/api/goals/{gid}/plan"),
                 ("GET", "/api/goals/{gid}/velocity")):
        assert want in have, want


def test_notes_api_routes_are_frozen(st):
    have = _routes(make_notes_api(NotesStore(st), todo=Todo(st)))
    for want in (("GET", "/api/notes"), ("POST", "/api/notes"), ("GET", "/api/notes/counts"), ("GET", "/api/notes/{nid}"),
                 ("PATCH", "/api/notes/{nid}"), ("DELETE", "/api/notes/{nid}"), ("POST", "/api/notes/{nid}/status"),
                 ("POST", "/api/notes/{nid}/start"), ("POST", "/api/notes/{nid}/goal"), ("POST", "/api/notes/{nid}/promote"),
                 ("POST", "/api/notes/{nid}/action"), ("POST", "/api/notes/sync")):
        assert want in have, want


# ---- chat entry points ----------------------------------------------------------------------------------------------------

def test_chat_slash_words_and_cards_are_frozen():
    assert SLASH["thread"][0] == ("thread_capture",) and not {"note", "notes", "goal", "goals", "plan"} & set(SLASH)
    assert parse_hints("/thread buy milk")[:3] == ("buy milk", ("thread_capture",), "")
    for card in ("thread_capture", "thread_list", "thread_get", "thread_update", "thread_pursue", "thread_state", "thread_link", "thread_merge", "thread_ask_answer", "thread_history", "thread_run"):
        assert card in CARDS, card


def test_context_sections_are_frozen():
    # PTR-21: "goals" and "notes" became one "threads" section.
    assert ORDER == ("date", "profile", "memory", "threads", "outcomes", "journeys", "origin", "thread")

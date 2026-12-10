"""PBD-02 / BD-T1: the BMAD ticket tree as a kanban board (real `tickets.py status` output from the PBD-00 spike)."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from kai.build.tickets import COLUMNS, BoardError, column_for, mark, parse_status, read_board

FIX = json.loads(Path("tests/fixtures/bmad_tickets_status.json").read_text(encoding="utf8"))


def test_columns_are_in_flow_order():
    assert [c for c, _ in COLUMNS] == ["backlog", "in-progress", "review", "blocked", "done", "dropped"]


@pytest.mark.parametrize("status,col", [
    ("draft", "backlog"), ("ready-for-dev", "backlog"), ("in-progress", "in-progress"), ("in-review", "review"), ("built", "review"),
    ("blocked", "blocked"), ("done", "done"), ("dropped", "dropped"), ("", "backlog"),
])
def test_status_maps_to_a_column(status, col):
    assert column_for({"status": status}) == col


def test_unknown_status_falls_back_to_bmad_state_then_backlog():
    assert column_for({"status": "weird", "state": "review"}) == "review"
    assert column_for({"status": "weird", "state": "nonsense"}) == "backlog"


def test_real_spike_output_becomes_a_board():
    b = parse_status(FIX)
    cols = {c["id"]: [t["ref"] for t in c["cards"]] for c in b["columns"]}
    assert cols["review"] == ["1.1"] and cols["backlog"] == ["1.2", "1.3"] and cols["done"] == []
    assert b["total"] == 3 and b["done"] == 0 and b["progress"] == 0.0
    assert b["ready"] == ["1.2", "1.3"] and b["initiative"] == "initiative-todo-cli"
    assert b["problems"] == [] and b["open_questions"] == 1


def test_card_keeps_what_the_ui_needs():
    card = next(t for c in parse_status(FIX)["columns"] for t in c["cards"] if t["ref"] == "1.1")
    assert card == {"ref": "1.1", "epic": "epic-todo-commands", "title": "Scaffold with add and list", "status": "built", "type": "story",
                    "risk": "low", "hitl": False, "after": [], "blocked_reason": "", "file": "story-scaffold-with-add-and-list.md"}


def test_progress_counts_done_and_dropped_is_left_out():
    data = {**FIX, "tickets": [{**FIX["tickets"][0], "status": "done"}, {**FIX["tickets"][1], "status": "dropped"}, FIX["tickets"][2]]}
    b = parse_status(data)
    assert b["total"] == 2 and b["done"] == 1 and b["progress"] == 0.5


def test_blocked_cards_are_listed_with_their_reason():
    data = {**FIX, "tickets": [{**FIX["tickets"][0], "status": "blocked", "blocked_reason": "ticket not resolved"}]}
    b = parse_status(data)
    assert b["blocked"] == [{"ref": "1.1", "reason": "ticket not resolved"}]


def test_all_done_means_complete():
    data = {**FIX, "tickets": [{**t, "status": "done"} for t in FIX["tickets"]]}
    b = parse_status(data)
    assert b["complete"] is True and b["progress"] == 1.0
    assert parse_status(FIX)["complete"] is False
    assert parse_status({**FIX, "tickets": []})["complete"] is False        # nothing sliced yet is not "complete"


@pytest.mark.parametrize("bad", [None, [], "x", {"tickets": "nope"}])
def test_malformed_output_is_a_board_error(bad):
    with pytest.raises(BoardError):
        parse_status(bad)


def fake(rc=0, out="", err="", seen=None):
    async def run(args, **kw):
        if seen is not None:
            seen.append((args, kw))
        return SimpleNamespace(returncode=rc, stdout=out, stderr=err, ok=rc == 0)
    return run


def ws(tmp_path):
    p = tmp_path / "_bmad" / "method" / "scripts"
    p.mkdir(parents=True, exist_ok=True)
    (p / "tickets.py").write_text("# stub", encoding="utf8")
    return tmp_path


async def test_read_board_runs_the_workspace_script(tmp_path):
    seen = []
    b = await read_board(ws(tmp_path), run=fake(out=json.dumps(FIX), seen=seen))
    args, kw = seen[0]
    assert args[:2] == ["uv", "run"] and args[2].endswith("tickets.py") and "--project-root" in args and args[-1] == "status"
    assert kw["cwd"] == str(tmp_path) and b["total"] == 3


async def test_read_board_without_the_script_says_to_bootstrap(tmp_path):
    with pytest.raises(BoardError, match="not set up"):
        await read_board(tmp_path, run=fake())


async def test_read_board_reports_a_failing_script(tmp_path):
    with pytest.raises(BoardError, match="exited 2"):
        await read_board(ws(tmp_path), run=fake(rc=2, err="frontmatter.py is missing"))


async def test_read_board_reports_non_json(tmp_path):
    with pytest.raises(BoardError, match="not JSON"):
        await read_board(ws(tmp_path), run=fake(out="hello"))


async def test_mark_builds_the_command_and_checks_the_result(tmp_path):
    seen = []
    await mark(ws(tmp_path), "1.1", "draft", run=fake(seen=seen))
    assert seen[0][0][-3:] == ["mark", "1.1", "draft"]
    seen.clear()
    await mark(ws(tmp_path), "1.1", "blocked", blocked="plan failed", run=fake(seen=seen))
    assert seen[0][0][-5:] == ["mark", "1.1", "blocked", "--blocked", "plan failed"]
    with pytest.raises(BoardError):
        await mark(ws(tmp_path), "1.1", "draft", run=fake(rc=1, err="no such ticket"))
    with pytest.raises(BoardError):
        await mark(ws(tmp_path), "1.1", "flying", run=fake())


async def test_read_board_takes_ready_stories_from_next_when_status_has_no_ready_entries(tmp_path):
    """Found live (PTM-61): current BMAD answers readiness in `next` (`ready_to_start`), not in `status`; Kai saw 'nothing ready' forever."""
    status = {k: v for k, v in FIX.items() if k != "ready_entries"}
    nxt = {"ready_to_start": [{"ref": "1.1", "id": 1}], "blocked": []}
    seen = []

    async def run(args, **kw):
        seen.append(args[-1])
        return SimpleNamespace(returncode=0, stdout=json.dumps(status if args[-1] == "status" else nxt), stderr="", ok=True)
    b = await read_board(ws(tmp_path), run=run)
    assert seen == ["status", "next"] and b["ready"] == ["1.1"]

"""LIVE acceptance for Teams (PTM-90). Opt-in: `KAI_LIVE_TEAMS=1 pytest -m live tests/test_live_teams.py -s`.

Uses the real Claude CLI for the planner, the drafts and the members (several calls, roughly USD 1-3 in total). Runs one brainstorm team,
then checks that the plan, the roster and the answer exist. Saving a drafted agent is a person's command, so that step is in
docs/guides/manual-test-teams.md. Never runs in the normal suite."""
import dataclasses
import os

import pytest

pytestmark = pytest.mark.live
if os.environ.get("KAI_LIVE_TEAMS") != "1":
    pytest.skip("set KAI_LIVE_TEAMS=1 to run a real team with the real Claude CLI (costs money)", allow_module_level=True)

from kai.__main__ import _build  # noqa: E402
from kai.config import load_config  # noqa: E402
from kai.store import Store  # noqa: E402
from kai.webapp import build_web  # noqa: E402

ASK = "brainstorm ideas for a small tool that helps a solo founder keep track of customer promises"


async def test_one_team_end_to_end(tmp_path):
    cfg = dataclasses.replace(load_config(), home=tmp_path)
    st = Store(tmp_path / "live.db")
    lib, approvals, _ = _build(cfg, st)
    _app, svc = build_web(cfg, st, lib, approvals, registry=None)
    teams = svc.teams
    assert teams is not None, "Teams are not wired in this install"

    s = await teams.start(ASK, "live-chat", forced=True)
    print("\nstart:", s.kind, s.message[:300])
    assert s.kind in ("started", "awaiting_plan"), s
    if s.kind == "awaiting_plan":
        s = await teams.approve(s.run_id)
    await teams.wait(s.run_id)
    row = teams.row(s.run_id)
    print("status:", row["status"], "members:", [(m["title"], m["status"]) for m in row["members"]], "cost:", row["cost_usd"])
    print("answer:\n", row["answer"][:1500])
    assert row["status"] == "done", (row["status"], row["error"], [(m["title"], m["status"], m["step"]) for m in row["members"]])
    assert all(m["status"] == "done" for m in row["members"]) and row["cost_usd"] > 0
    assert row["answer"].strip()
    assert not lib.all_skills() or all(r["status"] != "approved" for r in lib.all_skills() if r["name"].startswith("team-")), \
        "nothing a team drafted may be saved without a person's command"

"""PG-02: `/agent run <name> <task>` - tag one agent in chat. The tag is a slash word (a hint, not a route): the agent runs as a real one-member team
run for this chat, with the chat's recent words as background data so a follow-up can build on its last answer."""
import asyncio

import pytest
from tests.test_teams_e2e import build, no_model

from kai.teams.chat import TeamChat
from kai.teams.runner import MemberResult

pytestmark = pytest.mark.fast


def test_slash_agent_run_starts_that_one_agent_and_its_answer_lands_in_this_chat(tmp_path):
    seen = []

    async def exec_fn(job):
        seen.append(job)
        return MemberResult(True, "Two high findings.", cost_usd=0.01, steps=2)

    svc, ts, chat = build(tmp_path, exec_fn, no_model)
    face = TeamChat(svc)
    assert face.handles("/agent run reviewer check my plan")

    async def go():
        text, meta = await face.command("/agent run reviewer check my plan", "c1", "user: hi\nassistant: here is the plan")
        await svc.wait(meta["team"]["id"])
        return text, meta
    text, meta = asyncio.run(go())
    assert text.startswith("On it") and [m["id"] for m in meta["team"]["members"]] == ["reviewer"]
    assert len(seen) == 1 and seen[0].role.role_id == "reviewer"
    assert "check my plan" in seen[0].goal and "here is the plan" in seen[0].goal and "background" in seen[0].goal.lower()
    sid, body, m = chat.posts[-1]
    assert sid == "c1" and "Two high findings." in body and m["team"]["status"] == "done"
    assert ts.list_runs("c1")[0]["team"].source == "solo:reviewer"


def test_run_without_a_name_task_or_a_live_agent_is_told_plainly_and_starts_nothing(tmp_path):
    svc, ts, chat = build(tmp_path, lambda job: None, no_model)
    face = TeamChat(svc)

    async def go():
        return [await face.command(c, "c1", "") for c in ("/agent run", "/agent run reviewer", "/agent run ghost do it")]
    out = asyncio.run(go())
    assert "Usage" in out[0][0] and "task" in out[1][0].lower() and "no live agent" in out[2][0].lower()
    assert ts.list_runs("c1") == []


def test_other_agent_commands_still_work_without_the_new_arguments(tmp_path):
    svc, *_ = build(tmp_path, lambda job: None, no_model)
    text, _ = asyncio.run(TeamChat(svc).command("/agent list"))
    assert "agent" in text.lower()

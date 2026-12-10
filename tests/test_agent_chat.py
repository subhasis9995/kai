"""PTM-72/73: `/agent ...` and plain words through AgentChat, the preview meta, audit rows `agent.*`, and TeamChat delegation."""
import asyncio

import pytest
from tests.test_agent_studio import ASK_OK, Ask, good, make

from kai.teams.agent_chat import AgentChat
from kai.teams.chat import TeamChat

pytestmark = pytest.mark.fast


class Audit:
    def __init__(self):
        self.rows = []

    def record(self, actor, action, ref, meta=None):
        self.rows.append((actor, action, ref, meta))


def env(tmp_path):
    studio, lib, st = make(tmp_path, Ask([good()]))
    studio.audit = Audit()
    return AgentChat(studio), studio, lib


def run(c):
    return asyncio.run(c)


def test_handles_only_the_studio_verbs():
    chat = AgentChat.__new__(AgentChat)
    assert chat.handles("/agent") and chat.handles("/agent list") and chat.handles("/agent new x") and chat.handles("/agents")
    assert not chat.handles("/agent bogus") and not chat.handles("/skill new x") and not chat.handles("agent new")


def test_new_shows_a_preview_with_commands_and_approve_goes_live_with_audit_rows(tmp_path):
    chat, studio, lib = env(tmp_path)
    text, meta = run(chat.command(f"/agent new {ASK_OK}"))
    p = meta["agent_preview"]
    assert "nothing is live yet" in text and p["passed"] and p["checks"] == {"lint": True, "review": True, "routing": True, "trial": True}
    assert [a["label"] for a in p["actions"]] == ["Approve", "Try", "Edit", "Discard"] and p["actions"][0]["send"] == "/agent approve tax-checker"
    text, meta = run(chat.command("/agent approve tax-checker"))
    assert "is live" in text and meta["agent_changed"]["action"] == "approved"
    assert [r[1] for r in studio.audit.rows] == ["agent.create", "agent.approve"]
    assert "tax-checker" in run(chat.command("/agent list"))[0]


def test_delete_asks_first_then_trashes_and_trash_and_restore_work(tmp_path):
    chat, studio, lib = env(tmp_path)
    run(chat.command(f"/agent new {ASK_OK}"))
    run(chat.command("/agent approve tax-checker"))
    assert "Reply `/agent delete tax-checker yes`" in run(chat.command("/agent delete tax-checker"))[0] and lib.list_trash() == []
    assert "Deleted" in run(chat.command("/agent delete tax-checker yes"))[0]
    assert "tax-checker" in run(chat.command("/agent trash"))[0]
    assert "Restored" in run(chat.command("/agent restore tax-checker"))[0]


def test_plain_words_create_change_delete_and_list(tmp_path):
    chat, studio, lib = env(tmp_path)
    text, meta = run(chat.request(ASK_OK))
    assert "agent_preview" in meta
    run(chat.command("/agent approve tax-checker"))
    studio.ask.drafts = [good(deliverable="rules, deadlines and penalties, each with its source")]
    text, meta = run(chat.request("change my tax checker agent so it also lists the penalties"))
    assert meta["agent_preview"]["staged"] is True
    assert "Delete the agent" in run(chat.request("delete the tax checker agent"))[0]
    assert "1 agents" in run(chat.request("what agents do I have?"))[0] or "agents:" in run(chat.request("list my agents"))[0]


def test_unknown_agent_and_empty_requests_are_answered_not_crashed(tmp_path):
    chat, studio, lib = env(tmp_path)
    assert "can't find an agent" in run(chat.command("/agent edit ghost make it better"))[0]
    assert "Tell me what the agent should do" in run(chat.command("/agent new"))[0]
    assert "no saved agents" in run(chat.command("/agent list"))[0]


def test_teamchat_delegates_agent_commands_to_the_studio(tmp_path):
    chat, studio, lib = env(tmp_path)
    from types import SimpleNamespace  # noqa: PLC0415
    tc = TeamChat(SimpleNamespace(agents_lib=lib), None, chat)
    assert tc.handles("/agent new x")
    text, meta = run(tc.command(f"/agent new {ASK_OK}"))
    assert "agent_preview" in meta


def test_promote_from_chat_only_for_a_drafted_role_of_a_finished_run(tmp_path):
    chat, studio, lib = env(tmp_path)
    text, _ = run(chat.command("/agent promote tr_missing nobody"))
    assert "I can only save an agent that a team run drafted" in text

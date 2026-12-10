"""PBD-06 / BD-1, BD-5: /build and /task in chat, control words, gate cards, the tool and its catalog card."""
from __future__ import annotations

import pytest
from tests.test_build_api import env  # noqa: F401  (service + fakes + roots)

from kai.build.chat import control_reply, control_target, finished_text, looks_like_app, on_build_finished, on_build_started, run_build_command
from kai.build.tools import register_build_tools
from kai.errors import NotFound
from kai.jobfocus import BuildJobControl
from kai.onebrain.request import Request
from kai.tools_registry import Risk, ToolRegistry


@pytest.mark.parametrize("text,yes", [
    ("make me a todo web app", True), ("build a React dashboard for invoices", True), ("I have an idea for a habit tracker", True),
    ("create a snake game in html", True), ("rename these files to lowercase", False), ("fix the bug in parser.py", False), ("app", False), ("", False),
])
def test_looks_like_app(text, yes):
    assert looks_like_app(text) is yes


def test_build_is_a_slash_hint_for_the_build_capability():
    r = Request.from_text("/build a todo web app", session="s1", history=[])
    assert r.slash == "build" and r.hints == ("build_app",) and r.text == "a todo web app"


async def test_run_build_command_starts_a_job_in_this_chat(env):  # noqa: F811
    svc, c, fake, tree, root = env
    reply, meta = await run_build_command(svc, "a tiny todo command line tool", session="s1")
    jid = meta["build_job"]
    assert "Started building" in reply and f"/build/{jid}" in reply and "prd" in reply
    assert meta["agent"] == "build" and meta["work"] == {"source": "build", "id": jid} and meta["link"] == f"/build/{jid}"
    assert svc.get(jid)["session"] == "s1"
    await svc.wait(jid)


async def test_run_build_command_without_text_explains_and_without_roots_says_why(env):  # noqa: F811
    svc, *_ = env
    reply, meta = await run_build_command(svc, "  ", session="s1")
    assert reply.startswith("Usage: /build") and meta == {}
    svc.default_workspace = lambda idea: (_ for _ in ()).throw(__import__("kai.errors", fromlist=["PolicyDenied"]).PolicyDenied("No folders are allowed", "Add one in Settings"))
    reply, meta = await run_build_command(svc, "a tiny todo command line tool", session="s1")
    assert "could not start" in reply and "No folders" in reply and meta == {}


async def test_gate_words_control_only_this_chats_build(env):  # noqa: F811
    svc, c, fake, tree, root = env
    jid = svc.store.create_job("x idea here", workspace="w", session="s1")
    svc.store.move(jid, "awaiting_approval")
    svc.store.set_flags(jid, gate="prd")
    assert control_target(svc, "s1", "go")[1:] == ("approve", "")
    assert control_target(svc, "s1", "looks good")[1] == "approve"
    assert control_target(svc, "s1", "changes: add CSV export")[1:] == ("changes", "add CSV export")
    assert control_target(svc, "s1", "stop")[1] == "stop"
    assert control_target(svc, "s1", "resume") is None              # waiting for approval, not stopped
    assert control_target(svc, "other", "go") is None                # another chat
    assert control_target(svc, "s1", "tell me a joke") is None
    assert control_target(svc, None, "go") is None


async def test_blocked_build_can_be_resumed_by_word_and_a_running_one_paused(env):  # noqa: F811
    svc, *_ = env
    a = svc.store.create_job("x idea here", workspace="w", session="s1")
    svc.store.move(a, "blocked", error="Story 1.2 stalled")
    assert control_target(svc, "s1", "resume")[1] == "resume" and control_target(svc, "s1", "pause") is None
    assert control_target(svc, "s1", "changes: x") is None             # only at a gate
    b = svc.store.create_job("y idea here", workspace="w", session="s2")
    svc.store.move(b, "running")
    assert control_target(svc, "s2", "pause")[1] == "pause" and control_target(svc, "s2", "go") is None


async def test_control_replies_drive_the_service(env):  # noqa: F811
    svc, c, fake, tree, root = env
    jid = await svc.start("A tiny todo command line tool", svc.default_workspace("todo"), session="s1")
    await svc.wait(jid)
    j = svc.get(jid)
    reply, meta = await control_reply(svc, j, "changes", "Add CSV export")
    assert "revising the prd" in reply and meta["build_job"] == jid
    await svc.wait(jid)
    reply, _ = await control_reply(svc, svc.get(jid), "status")
    assert "awaiting approval" in reply and f"/build/{jid}" in reply
    reply, _ = await control_reply(svc, svc.get(jid), "approve")
    assert reply.startswith("Approved the prd")
    await svc.wait(jid)
    reply, _ = await control_reply(svc, svc.get(jid), "resume")                         # not stopped: the service's own message, not a crash
    assert "waiting for your approval" in reply
    reply, _ = await control_reply(svc, svc.get(jid), "stop")
    assert reply.startswith("Stopped the build") and svc.get(jid)["status"] == "cancelled"


async def test_job_focus_returns_a_build_control_decision(env):  # noqa: F811
    svc, *_ = env
    jid = svc.store.create_job("x idea here", workspace="w", session="s1")
    svc.store.move(jid, "awaiting_approval")
    ctl = BuildJobControl(service=svc)
    req = Request.from_text("go", session="s1", history=[])
    d = await ctl.handle("s1", "go", req)
    assert d is not None and d.shape == "build_control" and d.arg[1] == "approve"
    assert await ctl.handle("s1", "what is the weather", req) is None
    assert await BuildJobControl(service=None).handle("s1", "go", req) is None


def row(status, **kw):
    base = {"id": "bld_1", "title": "Todo", "status": status, "phase": "prd", "workspace": "C:/p/todo", "cost": 1.234, "error": "", "session": "s1",
            "flags": {"gate": "prd", "counters": {"rev:prd": 2}}}
    return {**base, **kw}


def test_finished_text_for_each_outcome():
    t = finished_text(row("awaiting_approval"))
    assert "the PRD is ready" in t and "/build/bld_1" in t and "**go**" in t and "changes:" in t and "2 of 3" in t
    assert "the finished stories" in finished_text(row("awaiting_approval", flags={"gate": "epic"}))
    d = finished_text(row("done", flags={"summary": {"stories": 3, "done": 3}}))
    assert "3 of 3 stories done" in d and "$1.23" in d and "C:/p/todo" in d
    b = finished_text(row("blocked", error="Story 1.2 stalled"))
    assert "stopped: Story 1.2 stalled" in b and "**resume**" in b


class FakeChat:
    def __init__(self):
        self.posts, self.ledger, self.event_bus = [], None, None
        outer = self

        class A:
            async def set_session_unread(self, sid, v):
                outer.posts.append(("unread", sid))
        self.st = type("S", (), {"a": A()})()

    async def _final(self, sid, kind, text, meta=None):
        self.posts.append((sid, kind, text, meta))


async def test_cards_are_posted_to_the_owning_chat_and_never_raise(env):  # noqa: F811
    chat = FakeChat()
    await on_build_started(chat, row("running"))
    await on_build_finished(chat, row("awaiting_approval"))
    assert [p[0] for p in chat.posts if p[0] != "unread"] == ["s1", "s1"] and ("unread", "s1") in chat.posts
    assert chat.posts[0][3]["work"] == {"source": "build", "id": "bld_1"}
    await on_build_finished(chat, row("done", session=""))                      # no chat: nothing posted
    assert len(chat.posts) == 3

    class Broken(FakeChat):
        async def _final(self, *a, **k):
            raise RuntimeError("boom")
    await on_build_finished(Broken(), row("done"))                                # swallowed


async def test_the_tool_registers_behind_a_probe_and_starts_a_build(env):  # noqa: F811
    svc, *_ = env
    reg = ToolRegistry()
    assert register_build_tools(reg, svc, probe=lambda: True) == ["build_app"]
    tool = reg.get("build_app")
    assert tool.risk == Risk.WRITE_EXTERNAL
    out = await tool.handler(idea="A tiny todo command line tool")
    assert "Started building" in out and "/build/" in out
    await svc.wait(svc.list(1)[0]["id"])
    reg2 = ToolRegistry()
    register_build_tools(reg2, svc, probe=lambda: False)
    with pytest.raises(NotFound):                                                # degraded honestly: no probe, no tool
        reg2.get("build_app")

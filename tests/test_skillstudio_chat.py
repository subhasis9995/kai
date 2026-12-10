"""PSK-21: the chat commands and plain-language requests for Skill Studio (scripted Claude, scripted trial loop)."""
import pytest
from tests.test_skillstudio_service import Claude, env, reply  # noqa: F401 - the `env` fixture and the scripted Claude

from kai.skillstudio.chat import SkillChat

ASK = "make me a skill that summarises my standup notes into done next and blockers"


@pytest.fixture
def chat(env):  # noqa: F811
    studio, lib, st, claude, brain, audit = env
    return SkillChat(studio), studio, lib, claude, brain


def test_which_commands_the_studio_owns(chat):
    c = chat[0]
    for yes in ("/skill new x y z", "/skill create x", "/skill delete a", "/skill restore a", "/skill approve a", "/skill discard a", "/skill try a b",
                "/skill rollback a", "/skill trash", "/skill edit standup also list blockers"):
        assert c.handles(yes), yes
    for no in ("/skills", "/skill standup", "/skill add x\nbody", "/skill edit standup\n---\ntext", "/skill enable x", "/skill", "hello", "/skill edit standup"):
        assert not c.handles(no), no


async def test_new_shows_a_preview_with_steps_checks_trial_and_the_next_commands(chat):
    c, *_ = chat
    text, meta = await c.command(f"/skill new {ASK}")
    assert "Skill ready for your approval: `standup-summary`" in text and "nothing is live yet" in text
    assert "1. Read the notes." in text and "Tools: mail_search" in text and "highest risk: READ" in text
    assert "dry-run trial passed" in text and "mail_search: ok" in text
    assert "`/skill approve standup-summary`" in text and "`/skill try standup-summary <your request>`" in text
    p = meta["skill_preview"]
    assert p["name"] == "standup-summary" and p["passed"] and p["checks"] == {"lint": True, "review": True, "routing": True, "trial": True}
    assert {"label": "Approve", "send": "/skill approve standup-summary"} in p["actions"]


async def test_approve_by_command_then_it_is_live(chat):
    c, studio, lib, claude, brain = chat
    await c.command(f"/skill new {ASK}")
    text, meta = await c.command("/skill approve standup-summary")
    assert "is live" in text and meta["skill_changed"]["action"] == "approved"
    assert brain.catalog().get("skill:standup-summary").healthy


async def test_an_unfinished_draft_does_not_offer_approve(chat):
    c, studio, lib, claude, brain = chat
    claude.review = [{"verdict": "fail", "unmet_requirements": ["no blockers"]}]
    text, meta = await c.command(f"/skill new {ASK}")
    assert "did not pass every check" in text and "no blockers" in text
    assert "/skill approve" not in text and meta["skill_preview"]["passed"] is False
    assert all(a["send"] != "/skill approve standup-summary" for a in meta["skill_preview"]["actions"])


async def test_an_existing_skill_gets_an_offer_not_a_duplicate(chat):
    c, studio, lib, claude, _ = chat
    lib.add_skill("standup", "---\ndescription: summarise my daily standup notes into done next and blockers\nexamples: summarise my standup | standup summary\n---\n1. read\n")
    text, meta = await c.command(f"/skill new {ASK}")
    assert "already have a skill" in text and meta["skill_need"]["offer"] == "exists_skill" and claude.calls == []
    text2, _ = await c.command(f"/skill new {ASK} anyway")
    assert claude.calls and "`standup-summary`" in text2  # forced: drafted (the overlap may fail routing, honestly)


async def test_claude_unavailable_is_said_plainly(chat):
    from kai.errors import ProviderDown
    c, studio, lib, claude, _ = chat
    claude.author = [ProviderDown("Claude is down")]
    text, _ = await c.command(f"/skill new {ASK}")
    assert "needs Claude" in text and lib.all_skills() == []


async def test_edit_shows_a_diff_and_approval_promotes_it(chat):
    c, studio, lib, claude, _ = chat
    await c.command(f"/skill new {ASK}")
    await c.command("/skill approve standup-summary")
    claude.author = [reply(body="1. Read the notes.\n2. Write done, next and blockers.\n3. Also list attachments.\n4. If unsure, ask the user.")]
    text, meta = await c.command("/skill edit standup-summary also list attachments")
    assert "Change ready for your approval" in text and "+3. Also list attachments." in text and meta["skill_preview"]["staged"]
    assert "attachments" not in lib.read_skill("standup-summary")
    await c.command("/skill approve standup-summary")
    assert "attachments" in lib.read_skill("standup-summary") and lib._meta("standup-summary")["version"] == 2
    text, meta = await c.command("/skill rollback standup-summary")
    assert "back to the text of v1" in text and "attachments" not in lib.read_skill("standup-summary")


async def test_edit_of_an_unknown_skill_and_missing_change(chat):
    c, *_ = chat
    assert "can't find a skill called `ghost`" in (await c.command("/skill edit ghost make it shorter"))[0]
    assert "Say what to change" in (await c.change("ghost", ""))[0]


async def test_delete_needs_a_yes_then_restore(chat):
    c, studio, lib, claude, brain = chat
    await c.command(f"/skill new {ASK}")
    await c.command("/skill approve standup-summary")
    text, _ = await c.command("/skill delete standup-summary")
    assert "Reply `/skill delete standup-summary yes`" in text and lib.all_skills()
    text, meta = await c.command("/skill delete standup-summary yes")
    assert "Deleted" in text and not lib.all_skills() and brain.catalog().get("skill:standup-summary") is None
    assert "standup-summary" in (await c.command("/skill trash"))[0]
    assert "Restored" in (await c.command("/skill restore standup-summary"))[0]
    assert "empty" in (await c.command("/skill trash"))[0]


async def test_a_shipped_skill_cannot_be_deleted(chat):
    c, studio, lib, *_ = chat
    lib.add_skill("python-tdd", "---\ndescription: tdd\n---\n1. t\n", source="hand")
    assert "cannot be deleted" in (await c.command("/skill delete python-tdd yes"))[0] and lib.all_skills()
    assert "cannot be deleted" in (await c.command("/skill delete python-tdd yes builtin"))[0] and lib.all_skills()


async def test_try_runs_dry_on_the_given_request(chat):
    c, *_ = chat
    await c.command(f"/skill new {ASK}")
    text, _ = await c.command("/skill try standup-summary summarise Monday")
    assert "Trial run of `standup-summary` on your request: passed" in text and "nothing was sent or changed" in text


async def test_plain_language_routes_create_change_delete_restore_list(chat):
    c, studio, lib, claude, _ = chat
    text, _ = await c.request(ASK)
    assert "ready for your approval" in text
    await c.command("/skill approve standup-summary")
    assert "Change ready" in (await c.request("change my standup summary skill so it also lists attachments"))[0]
    assert "Delete the skill `standup-summary`?" in (await c.request("please delete my standup summary skill"))[0]
    await c.command("/skill delete standup-summary yes")
    assert "Restored" in (await c.request("restore the standup summary skill"))[0]
    assert "standup-summary" in (await c.request("what skills do I have"))[0]


async def test_empty_request_asks_what_the_skill_should_do(chat):
    c, *_ = chat
    assert "Tell me what the skill should do" in (await c.create(" "))[0]

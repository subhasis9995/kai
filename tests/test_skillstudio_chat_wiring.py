"""PSK-21: the ChatEngine hands `/skill new|approve|run...` and plain "make me a skill" to Skill Studio, and live skills are callable at once."""
import pytest
from tests.test_skillstudio_service import env  # noqa: F401 - the studio fixture (scripted Claude, scripted trial loop)

from kai.chat import ChatEngine
from kai.onebrain.brain import Brain
from kai.onebrain.catalog import Catalog, skill_cards
from kai.skillstudio.chat import SkillChat

ASK = "make me a skill that summarises my standup notes into done next and blockers"


@pytest.fixture
def eng(env):  # noqa: F811
    studio, lib, st, claude, _brain, _audit = env
    llm_calls = []
    e = ChatEngine(st, lambda k, p: (llm_calls.append(k) or "ok"), lambda q: [], skills=lib)
    e.onebrain = Brain(lambda k, p: "chat", catalog_fn=lambda: Catalog([*Catalog.build().all(), *skill_cards(lib.skills_dir)]))
    lib.subscribe(e.onebrain.refresh_now)
    e.skillstudio = SkillChat(studio)
    return e, lib, claude, llm_calls


async def say(e, text):
    return (await e.handle(text))[-1]["content"]


async def test_slash_new_then_approve_then_the_old_commands_still_work(eng):
    e, lib, claude, _ = eng
    out = await say(e, f"/skill new {ASK}")
    assert "ready for your approval" in out and lib._meta("standup-summary")["status"] == "draft"
    assert "is live" in await say(e, "/skill approve standup-summary")
    assert "standup-summary" in await say(e, "/skills")                 # legacy list
    assert "Steps" in await say(e, "/skill standup-summary") or "Read the notes" in await say(e, "/skill standup-summary")


async def test_plain_words_reach_the_studio_not_the_chat_model(eng):
    e, lib, claude, llm_calls = eng
    out = await say(e, ASK)
    assert "ready for your approval" in out and claude.count("skill_author") == 1


async def test_skill_run_pins_the_live_skill_and_refuses_a_draft(eng):
    e, lib, claude, _ = eng
    await say(e, f"/skill new {ASK}")
    out = await say(e, "/skill run standup-summary Monday notes")
    assert "can't do that here" in out and "draft" in out          # a draft is not callable
    await say(e, "/skill approve standup-summary")
    d = await e.onebrain.decide(e._request("/skill run standup-summary Monday notes", "s", ""))
    assert d.shape == "loop" and d.capability == "skill:standup-summary" and d.request.text == "Monday notes"

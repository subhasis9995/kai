"""PB-20 / BF-C6: which model drives a browser run. `browser.agent_tier` = auto | local | claude. In auto the run starts local and escalates on
evidence, except goals that look like buying/comparing/multi-site work, which start on Claude. Escalation survives resumes."""
import json

import pytest
from tests.test_browser_flow_repro import (
    J,
    actions,
    approve_and_resume,
    cleanup,  # noqa: F401 - fixture
    make_flow,
    ref_in,
    site,  # noqa: F401 - fixture
    skip_if_no_browser,
)

from kai.agent_loop import Final
from kai.browser.agent import EscalatingModel, starts_on_strong

# ---- which goals start on the stronger model ------------------------------------------------------------------------------

@pytest.mark.parametrize("goal", [
    "buy the cheapest phone on amazon.in", "compare prices of the iPhone on amazon.in and flipkart.com",
    "order a pizza", "book a table for two tonight", "find the lowest price for a 55 inch tv",
    "add the laptop to the cart and go to checkout", "check amazon.in and flipkart.com for earbuds",
])
def test_buying_comparing_and_multi_site_goals_start_on_the_stronger_model(goal):
    assert starts_on_strong(goal)


@pytest.mark.parametrize("goal", [
    "open example.com and tell me the title", "what is the main heading of the python.org home page",
    "search wikipedia for kai", "read the latest headline on the news site", "",
])
def test_plain_reading_goals_start_local(goal):
    assert not starts_on_strong(goal)


@pytest.mark.parametrize("goal", ["read the bookmarks page", "show me the reorder policy text", "what does the subscribers page say"])
def test_a_trigger_word_inside_another_word_does_not_start_on_the_stronger_model(goal):
    assert not starts_on_strong(goal)


# ---- the model wrapper ---------------------------------------------------------------------------------------------------

class M:
    def __init__(self, name):
        self.name, self.calls = name, 0

    async def next(self, goal, history, tools):
        self.calls += 1
        return Final(self.name)


async def test_start_strong_uses_the_stronger_model_from_the_first_step_without_an_escalation_event():
    fired = []
    local, strong = M("local"), M("strong")
    esc = EscalatingModel(local, strong, on_escalate=lambda: fired.append(1), start_strong=True)
    assert (await esc.next("g", [], [])).text == "strong"
    assert local.calls == 0 and fired == []


async def test_start_strong_without_a_stronger_model_falls_back_to_local():
    local = M("local")
    esc = EscalatingModel(local, None, start_strong=True)
    assert (await esc.next("g", [], [])).text == "local"


# ---- inside a real run ---------------------------------------------------------------------------------------------------

def tiers(tmp_path, site, setting=None, goal="what is the title", local_steps=None, strong_steps=None):  # noqa: F811
    seen = {"local": [], "strong": []}

    def local(kind, prompt):
        seen["local"].append(prompt)
        return (local_steps or [J(final="local answer")])[min(len(seen["local"]) - 1, len(local_steps or [1]) - 1)]

    def strong(kind, prompt):
        seen["strong"].append(prompt)
        return (strong_steps or [J(final="strong answer")])[min(len(seen["strong"]) - 1, len(strong_steps or [1]) - 1)]
    b = make_flow(tmp_path, site, interact=True, asks=local)
    if setting:
        b.st.set_setting("browser.agent_tier", setting)
    b.agent.strong = type(b.agent.local)(strong, kind="agent_step", prompt="browser_step", compactor=b.agent.local._compact)
    return b, seen


def test_auto_runs_an_ordinary_goal_on_the_local_model(tmp_path, site, cleanup):  # noqa: F811
    b, seen = tiers(tmp_path, site)
    cleanup.append(b)
    skip_if_no_browser(b)
    got = b.runs.get(b.runs.start("what is the title")["id"])
    assert got["final"] == "local answer" and seen["strong"] == [] and got["start_tier"] == "local" and got["escalated"] == 0


def test_auto_starts_a_buying_goal_on_claude(tmp_path, site, cleanup):  # noqa: F811
    b, seen = tiers(tmp_path, site)
    cleanup.append(b)
    skip_if_no_browser(b)
    got = b.runs.get(b.runs.start("buy the cheapest phone")["id"])
    assert got["final"] == "strong answer" and seen["local"] == [] and got["start_tier"] == "claude"
    assert got["escalated"] == 0       # started there: that is not an escalation


def test_tier_claude_forces_claude_for_any_goal(tmp_path, site, cleanup):  # noqa: F811
    b, seen = tiers(tmp_path, site, setting="claude")
    cleanup.append(b)
    skip_if_no_browser(b)
    got = b.runs.get(b.runs.start("what is the title")["id"])
    assert got["final"] == "strong answer" and seen["local"] == [] and got["start_tier"] == "claude"


def test_tier_local_never_uses_claude_even_for_a_buying_goal_or_after_errors(tmp_path, site, cleanup):  # noqa: F811
    bad = [json.dumps({"tool": "browser_click", "args": {"ref": "e999"}})] * 3 + [J(final="gave up")]
    b, seen = tiers(tmp_path, site, setting="local", local_steps=bad)
    cleanup.append(b)
    skip_if_no_browser(b)
    got = b.runs.get(b.runs.start("buy the cheapest phone")["id"])
    assert seen["strong"] == [] and got["start_tier"] == "local" and got["escalated"] == 0


def test_auto_escalates_after_repeated_errors_as_before(tmp_path, site, cleanup):  # noqa: F811
    bad = [J("browser_click", {"ref": "e999"})] * 4
    b, seen = tiers(tmp_path, site, local_steps=bad)
    cleanup.append(b)
    skip_if_no_browser(b)
    got = b.runs.get(b.runs.start("what is the title")["id"])
    assert got["escalated"] == 1 and got["final"] == "strong answer" and got["start_tier"] == "local"


def test_a_run_that_escalated_stays_on_the_stronger_model_after_an_approval(tmp_path, site, cleanup):  # noqa: F811
    local_steps = [J("browser_open", {"url": site.base + "/shop"}), J("browser_click", {"ref": "e999"}), J("browser_click", {"ref": "e998"})]
    seen = {"local": 0, "strong": 0}

    def local(kind, prompt):
        seen["local"] += 1
        return local_steps[min(seen["local"] - 1, len(local_steps) - 1)]

    def strong(kind, prompt):
        seen["strong"] += 1
        if seen["strong"] == 1:
            return J("browser_snapshot")
        if seen["strong"] == 2:
            return J("browser_click", {"ref": ref_in(prompt, "link", "Today's Deals")})
        return J(final="strong finished")
    b = make_flow(tmp_path, site, interact=False, asks=local)
    b.agent.strong = type(b.agent.local)(strong, kind="agent_step", prompt="browser_step", compactor=b.agent.local._compact)
    cleanup.append(b)
    skip_if_no_browser(b)
    rid = b.runs.start("what is the title")["id"]
    assert b.runs.get(rid)["escalated"] == 1
    before = seen["local"]
    approve_and_resume(b, rid)
    assert b.runs.get(rid)["final"] == "strong finished"
    assert seen["local"] == before          # the weak model was not used again after the approval
    assert len(actions(b.runs.get(rid)["history"])) >= 4


def test_the_tier_choice_is_recorded_once_and_survives_a_changed_setting(tmp_path, site, cleanup):  # noqa: F811
    b, seen = tiers(tmp_path, site, setting="claude")
    cleanup.append(b)
    skip_if_no_browser(b)
    rid = b.runs.start("what is the title")["id"]
    b.st.set_setting("browser.agent_tier", "local")
    assert b.runs.get(rid)["start_tier"] == "claude"


def test_no_claude_available_means_the_local_model_does_the_work(tmp_path, site, cleanup):  # noqa: F811
    b = make_flow(tmp_path, site, interact=True, asks=lambda k, p: J(final="local answer"))
    b.agent.strong = None
    cleanup.append(b)
    skip_if_no_browser(b)
    got = b.runs.get(b.runs.start("buy the cheapest phone")["id"])
    assert got["final"] == "local answer" and got["start_tier"] == "local"

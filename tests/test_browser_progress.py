"""PB-18 / BF-C4: a progress detector that notices a run going in circles on a page that does not change, even when the actions
differ (alternating snapshot/find) or are separated by other steps. No browser needed."""
import json

import pytest
from pydantic import BaseModel
from tests.test_agent_loop import env  # noqa: F401 - shared fixture (registry + executor + killswitch)

from kai.agent_loop import Act, AgentLoop, Final, ScriptedModel
from kai.browser.progress import PageProgress
from kai.tools_registry import Risk, Tool, Untrusted


def snap(*names, y=0, url="https://shop.example.com/"):
    """What a snapshot observation looks like to the model (refs differ between snapshots of the same page)."""
    lines = [f"URL: {url}", "TITLE: Shop", f"SCROLL: {y}/2000 (viewport 800)", "ELEMENTS:"]
    lines += [f'[e{i + 7}] link "{n}"' for i, n in enumerate(names)]
    return "\n".join(lines)


def step(p, tool, args=None, text="", ok=True):
    act = Act(tool, args or {})
    reason = p.check(act)
    if reason is None:
        p.observe(act, text if ok else "ERROR: nope")
    return reason


def test_the_same_action_three_times_on_an_unchanged_page_is_blocked_before_the_third():
    p = PageProgress()
    page = snap("Home", "Deals")
    assert step(p, "browser_snapshot", text=page) is None
    assert step(p, "browser_click", {"ref": "e8"}, text="clicked") is None
    assert step(p, "browser_snapshot", text=page) is None
    assert step(p, "browser_click", {"ref": "e8"}, text="clicked") is None
    assert step(p, "browser_snapshot", text=page) is None
    reason = step(p, "browser_click", {"ref": "e8"}, text="clicked")
    assert reason and "browser_click" in reason and "did not change" in reason


def test_the_same_action_is_fine_again_once_the_page_changed():
    p = PageProgress()
    assert step(p, "browser_snapshot", text=snap("Home")) is None
    assert step(p, "browser_click", {"ref": "e8"}, text="ok") is None
    assert step(p, "browser_snapshot", text=snap("Home", "Results")) is None   # the page changed: counters start over
    assert step(p, "browser_click", {"ref": "e8"}, text="ok") is None
    assert step(p, "browser_snapshot", text=snap("Home", "Results", "More")) is None
    assert step(p, "browser_click", {"ref": "e8"}, text="ok") is None


def test_ref_numbers_do_not_make_an_unchanged_page_look_changed():
    a = snap("Home", "Deals")
    b = a.replace("[e7]", "[e41]").replace("[e8]", "[e42]")   # same page, re-numbered
    assert PageProgress.fingerprint(a) == PageProgress.fingerprint(b)


def test_scrolling_the_page_counts_as_a_change():
    assert PageProgress.fingerprint(snap("Home", y=0)) != PageProgress.fingerprint(snap("Home", y=600))


def test_alternating_observations_of_an_unchanged_page_are_a_stall():
    p = PageProgress()
    page = snap("Home", "Deals")
    assert step(p, "browser_open", {"url": "https://shop.example.com"}, text="Opened") is None
    assert step(p, "browser_snapshot", text=page) is None
    assert step(p, "browser_find", {"text": "mobiles"}, text="no matches") is None
    assert step(p, "browser_snapshot", text=page) is None
    assert step(p, "browser_find", {"text": "mobiles"}, text="no matches") is None
    reason = step(p, "browser_snapshot", text=page)
    assert reason and "same page" in reason


def test_an_action_between_observations_resets_the_observation_streak():
    page = snap("Home")
    q = PageProgress()
    assert step(q, "browser_snapshot", text=page) is None
    assert step(q, "browser_find", {"text": "a"}, text="x") is None
    assert step(q, "browser_type", {"ref": "e7", "text": "hello"}, text="typed") is None
    assert step(q, "browser_snapshot", text=snap("Home", "typed")) is None
    assert step(q, "browser_find", {"text": "b"}, text="x") is None


def test_filling_a_form_without_snapshots_is_not_a_stall():
    p = PageProgress()
    assert step(p, "browser_snapshot", text=snap("Name", "Email", "City", "Zip", "Phone", "Notes")) is None
    for i, (ref, text) in enumerate([("e7", "Ada"), ("e8", "a@b.co"), ("e9", "Kolkata"), ("e10", "700001"), ("e11", "555"), ("e12", "hi")]):
        assert step(p, "browser_type", {"ref": ref, "text": text}, text="typed") is None, i


def test_navigation_starts_a_new_page():
    p = PageProgress()
    page = snap("Home")
    assert step(p, "browser_snapshot", text=page) is None
    assert step(p, "browser_click", {"ref": "e7"}, text="ok") is None
    assert step(p, "browser_snapshot", text=page) is None
    assert step(p, "browser_click", {"ref": "e7"}, text="ok") is None
    assert step(p, "browser_open", {"url": "https://shop.example.com/other"}, text="Opened") is None
    assert step(p, "browser_click", {"ref": "e7"}, text="ok") is None   # a new page: the count is fresh


def test_failed_actions_still_count_as_tried():
    p = PageProgress()
    page = snap("Home")
    assert step(p, "browser_snapshot", text=page) is None
    for _ in range(2):
        assert step(p, "browser_click", {"ref": "e7"}, ok=False) is None
    assert step(p, "browser_click", {"ref": "e7"}) is not None


def test_session_id_does_not_make_two_identical_actions_different():
    p = PageProgress()
    page = snap("Home")
    assert step(p, "browser_snapshot", text=page) is None
    assert step(p, "browser_click", {"ref": "e7", "session_id": "s1"}, text="ok") is None
    assert step(p, "browser_click", {"ref": "e7"}, text="ok") is None
    assert step(p, "browser_click", {"ref": "e7", "session_id": "s1"}, text="ok") is not None


def test_summary_lists_what_was_tried():
    p = PageProgress()
    page = snap("Home")
    step(p, "browser_open", {"url": "https://shop.example.com"}, text="Opened")
    step(p, "browser_snapshot", text=page)
    step(p, "browser_type", {"ref": "e7", "text": "mobiles"}, text="typed")
    step(p, "browser_type", {"ref": "e7", "text": "mobiles"}, text="typed")
    s = p.summary()
    assert "browser_open" in s and "browser_snapshot" in s and "browser_type" in s and "2" in s


def test_reset_clears_the_counters_but_keeps_the_tally():
    p = PageProgress()
    page = snap("Home")
    step(p, "browser_snapshot", text=page)
    step(p, "browser_click", {"ref": "e7"}, text="ok")
    step(p, "browser_snapshot", text=page)
    step(p, "browser_click", {"ref": "e7"}, text="ok")
    step(p, "browser_snapshot", text=page)
    p.reset()
    assert step(p, "browser_click", {"ref": "e7"}, text="ok") is None
    assert "browser_click" in p.summary()


def test_from_history_rebuilds_the_state_so_resumes_do_not_forget():
    page = snap("Home")
    hist = ["ACTION browser_snapshot " + json.dumps({}), f"RESULT <<<UNTRUSTED source=browser {page} >>>",
            "ACTION browser_click " + json.dumps({"ref": "e8"}), "RESULT clicked",
            "ACTION browser_snapshot " + json.dumps({}), f"RESULT <<<UNTRUSTED source=browser {page} >>>",
            "ACTION browser_click " + json.dumps({"ref": "e8"}), "RESULT clicked"]
    p = PageProgress.from_history(hist)
    wrapped = f"<<<UNTRUSTED source=browser {page} >>>"   # the loop observes the same wrapped text it stores in the history
    assert step(p, "browser_snapshot", text=wrapped) is None
    assert step(p, "browser_click", {"ref": "e8"}, text="clicked") is not None


# ---- inside the loop --------------------------------------------------------------------------------------------------

class Q(BaseModel):
    q: str = ""


@pytest.fixture
def loop_env(env):  # noqa: F811
    reg, ex, ks, _ = env
    page = snap("Home", "Deals")
    reg.register(Tool("browser_snapshot", "snap", Q, Risk.READ, lambda q="": Untrusted("browser", page), untrusted_output=True))
    reg.register(Tool("browser_find", "find", Q, Risk.READ, lambda q="": Untrusted("browser", "no matches"), untrusted_output=True))
    return reg, ex, ks


async def test_loop_stops_a_wandering_run_with_a_summary_of_what_was_tried(loop_env):
    reg, ex, ks = loop_env
    script = [Act("browser_snapshot", {}), Act("browser_find", {"q": "a"}), Act("browser_snapshot", {}),
              Act("browser_find", {"q": "b"}), Act("browser_snapshot", {}), Act("browser_find", {"q": "c"})] * 3
    res = await AgentLoop(ScriptedModel(script), ex, reg, killswitch=ks, progress=PageProgress()).run("g")
    assert res.status == "stalled"
    assert "not making progress" in res.final and "browser_snapshot" in res.final
    assert res.steps <= 6


async def test_loop_hands_a_stall_to_a_stronger_model_once_before_giving_up(loop_env):
    reg, ex, ks = loop_env

    class Weak:
        escalated = False

        async def next(self, goal, history, tools):
            if self.escalated:
                return Final("the page has two links")
            return Act("browser_snapshot", {}) if len(history) % 4 == 0 else Act("browser_find", {"q": str(len(history))})

        async def on_stall(self):
            if self.escalated:
                return False
            self.escalated = True
            return True
    m = Weak()
    res = await AgentLoop(m, ex, reg, killswitch=ks, progress=PageProgress()).run("g")
    assert res.status == "done" and res.final == "the page has two links" and m.escalated


async def test_loop_without_a_progress_detector_behaves_as_before(loop_env):
    reg, ex, ks = loop_env
    # H-L5: repeating alternating actions now stalls via repeat budget
    script = [Act("browser_snapshot", {}), Act("browser_find", {"q": "a"})] * 6
    res = await AgentLoop(ScriptedModel(script), ex, reg, killswitch=ks, max_steps=8).run("g")
    assert res.status == "stalled"
    # non-repeating actions still run until max_steps
    script_distinct = [Act("browser_find", {"q": str(i)}) for i in range(10)]
    res2 = await AgentLoop(ScriptedModel(script_distinct), ex, reg, killswitch=ks, max_steps=4).run("g")
    assert res2.status == "max_steps"


async def test_loop_time_budget_ends_the_run_cleanly(loop_env):
    reg, ex, ks = loop_env
    res = await AgentLoop(ScriptedModel([Act("browser_snapshot", {})] * 5), ex, reg, killswitch=ks, deadline=0.0).run("g")
    assert res.status == "max_steps" and "time budget" in res.final.lower()

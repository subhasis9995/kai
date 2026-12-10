"""A weak local model that repeats a valid action must hand over to the stronger tier once before the loop gives up;
and the in-app browser agent must be offered the new (safe) browser tools."""
import json

from pydantic import BaseModel
from tests.test_agent_loop import env  # noqa: F401 - shared fixture (registry + executor + killswitch)

from kai.agent_loop import Act, AgentLoop, Final, ScriptedModel
from kai.browser.agent import BROWSER_TOOLS, BrowserAgent, EscalatingModel
from kai.browser.tools import register_browser_tools
from kai.cognition import TieredModel
from kai.policy import Ctx
from kai.tools_registry import ToolRegistry


class Stuck:
    """Repeats one action until `on_stall` escalates it, then answers. `can_escalate=False` never escalates."""

    def __init__(self, can_escalate=True, still_stuck_after=False):
        self.escalated, self.can_escalate, self.still_stuck, self.stalls, self.seen = False, can_escalate, still_stuck_after, 0, []

    async def next(self, goal, history, tools):
        self.seen.append(list(history))
        if self.escalated and not self.still_stuck:
            return Final("answered by the stronger model")
        return Act("read_web", {"q": "a"})

    async def on_stall(self):
        self.stalls += 1
        if self.escalated or not self.can_escalate:
            return False
        self.escalated = True
        return True


async def test_loop_escalates_on_stall_then_finishes(env):  # noqa: F811
    reg, ex, ks, _ = env
    m = Stuck()
    res = await AgentLoop(m, ex, reg, killswitch=ks).run("g")
    assert res.status == "done" and res.final == "answered by the stronger model"
    assert m.stalls == 1
    assert any(line.startswith("NOTE") and "repeat" in line.lower() for line in m.seen[-1])


async def test_loop_still_stalls_when_model_cannot_escalate(env):  # noqa: F811
    reg, ex, ks, _ = env
    m = Stuck(can_escalate=False)
    res = await AgentLoop(m, ex, reg, killswitch=ks).run("g")
    assert res.status == "stalled" and m.stalls == 1


async def test_loop_stalls_for_real_when_stronger_model_is_also_stuck(env):  # noqa: F811
    reg, ex, ks, _ = env
    m = Stuck(still_stuck_after=True)
    res = await AgentLoop(m, ex, reg, killswitch=ks).run("g", )
    assert res.status == "stalled" and m.stalls == 2


async def test_models_without_on_stall_keep_the_old_behaviour(env):  # noqa: F811
    reg, ex, ks, _ = env
    res = await AgentLoop(ScriptedModel([Act("read_web", {"q": "a"})] * 5), ex, reg, killswitch=ks).run("g")
    assert res.status == "stalled"


async def test_escalating_model_on_stall_switches_to_strong_once():
    fired = []

    class M:
        def __init__(self, name):
            self.name = name

        async def next(self, goal, history, tools):
            return Final(self.name)

    esc = EscalatingModel(M("local"), M("strong"), on_escalate=lambda: fired.append(1))
    assert (await esc.next("g", [], [])).text == "local"
    assert await esc.on_stall() is True and fired == [1]
    assert (await esc.next("g", [], [])).text == "strong"
    assert await esc.on_stall() is False and fired == [1]


async def test_escalating_model_without_strong_cannot_escalate():
    esc = EscalatingModel(object(), None)
    assert await esc.on_stall() is False


async def test_tiered_model_on_stall_goes_local_to_claude_only():
    tiers = []

    class LLM:
        async def ask(self, kind, prompt, *, tier=None, **kw):
            from kai.gateway_llm import Reply
            tiers.append(tier)
            return Reply(json.dumps({"final": tier}), tier, tier, tier, 1, 1, 1)

    m = TieredModel(LLM(), on_escalate=lambda t: tiers.append(f"->{t}"))
    assert await m.on_stall() is True
    assert (await m.next("g", [], [])).text == "claude"
    assert await m.on_stall() is False  # already on the stronger tier: a genuine stall


async def test_browser_agent_escalates_from_a_repeating_local_model(env):  # noqa: F811
    reg, ex, ks, _ = env

    class Snap(BaseModel):
        pass

    from kai.tools_registry import Risk, Tool
    reg.register(Tool("browser_snapshot", "snap", Snap, Risk.READ, lambda: "page: Example Domain"))
    local = lambda kind, prompt: json.dumps({"tool": "browser_snapshot", "args": {}})  # noqa: E731
    strong = lambda kind, prompt: json.dumps({"final": "Example Domain"})  # noqa: E731
    events = []
    agent = BrowserAgent(ex, reg, local, strong, max_steps=10, killswitch=ks)
    run = await agent.run("what is the title", Ctx(actor="user", user_text="x"), on_event=events.append)
    assert run.result.status == "done" and run.result.final == "Example Domain"
    assert run.escalated is True
    assert {"type": "escalated"} in events


# ---- the in-app agent sees the new safe tools --------------------------------------------------------------------

EXCLUDED_FROM_AGENT = {"browser_attach", "browser_evaluate_js", "browser_cookies_get", "browser_cookies_set",
                       "browser_upload"}
NEW_SAFE = {"browser_hover", "browser_back", "browser_forward", "browser_reload", "browser_tabs_list",
            "browser_tab_new", "browser_tab_switch", "browser_tab_close", "browser_dialog", "browser_drag",
            "browser_wait_idle", "browser_console_log", "browser_network_log"}


class _Mgr:
    sessions: dict = {}
    headless = True

    def default_session(self):
        return None


def test_agent_offers_new_safe_tools_and_withholds_dangerous_ones():
    assert NEW_SAFE <= BROWSER_TOOLS
    assert not EXCLUDED_FROM_AGENT & BROWSER_TOOLS


def test_every_registered_browser_tool_is_a_conscious_agent_decision():
    reg = ToolRegistry()
    registered = set(register_browser_tools(reg, _Mgr()))
    undecided = {n for n in registered if n.startswith("browser_")} - BROWSER_TOOLS - EXCLUDED_FROM_AGENT
    assert not undecided, f"decide whether the in-app browser agent may use: {sorted(undecided)}"

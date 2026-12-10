"""PB-16 / BF-C2: the model's working memory for a browser run - a "tried so far" list that is never dropped, the last three observations
in full, older observations shortened. No browser needed."""
import json

from kai.agent_loop import LLMActionModel
from kai.browser.memory import compact_browser, compact_tools, tried_so_far

PAGE = 'URL: https://shop.example.com/\nTITLE: Shop\nSCROLL: 0/2000 (viewport 800)\nELEMENTS:\n[e7] link "Home"\n[e8] searchbox "Search shop"\n' + "x" * 600


def act(tool, **args):
    return f"ACTION {tool} {json.dumps(args)}"


def res(text="ok"):
    return f"RESULT {text}"


def history(n=3):
    h = [act("browser_open", url="https://shop.example.com"), res("Opened session s1: Shop (https://shop.example.com)"),
         act("browser_snapshot"), res(f"<<<UNTRUSTED source=browser {PAGE} >>>")]
    for i in range(n):
        h += [act("browser_scroll", dy=100 + i), res(f"scrolled {i}")]
    return h


def test_nothing_yet_is_an_empty_memory():
    assert compact_browser([]) == ""


def test_the_tried_list_names_every_action_with_its_outcome():
    t = tried_so_far(history(1))
    assert t[0].startswith("browser_open") and "url=https://shop.example.com" in t[0] and "ok" in t[0]
    assert t[1].startswith("browser_snapshot")


def test_the_first_action_is_still_listed_after_a_hundred_more():
    out = compact_browser(history(100))
    tried = out.split("LATEST")[0]
    assert "TRIED SO FAR" in tried and "1. browser_open" in tried and "browser_snapshot" in tried
    assert "browser_scroll x" in tried      # the long middle is counted by tool, not lost


def test_outcomes_are_labelled_so_a_failure_is_not_forgotten():
    h = [act("browser_click", ref="e5"), res("ERROR: no element with ref 'e5' on the current page"),
         act("browser_type", ref="e8", text="mobiles"), res("REVIEW_REQUIRED (review abc): first 'interact' use of x"),
         res("the user approved and the action was performed"),
         act("browser_click", ref="e9"), res("the user did not approve the action (rejected); do not retry it"),
         act("browser_click", ref="e10"), res("DENIED: nope")]
    t = tried_so_far(h)
    assert "error" in t[0].lower() and "approved" in t[1].lower() and "not approved" in t[2].lower() and "denied" in t[3].lower()


def test_a_review_that_is_still_waiting_says_so():
    t = tried_so_far([act("browser_click", ref="e5"), res("REVIEW_REQUIRED (review abc): first 'interact' use of x")])
    assert "waiting" in t[0].lower()


def test_repeats_are_collapsed_with_a_count():
    h = []
    for _ in range(4):
        h += [act("browser_type", ref="e8", text="mobiles"), res("typed")]
    t = tried_so_far(h)
    assert len(t) == 1 and "x4" in t[0]


def test_the_last_three_observations_are_in_full_and_older_ones_are_not():
    h = history(0) + [act("browser_snapshot"), res(f"<<<UNTRUSTED source=browser {PAGE}-OLDEST >>>")]
    for i in range(3):
        h += [act("browser_read"), res(f"<<<UNTRUSTED source=browser PAGE-NEWER-{i} " + "y" * 800 + " >>>")]
    out = compact_browser(h)
    latest = out.split("LATEST")[1]
    assert "PAGE-NEWER-0" in latest and "PAGE-NEWER-2" in latest and "OLDEST" not in latest
    assert "yyyy" in latest      # in full, not shortened


def test_a_user_note_is_never_dropped():
    h = ["NOTE from the user: use amazon.in"] + history(60)
    assert "use amazon.in" in compact_browser(h)


def test_the_memory_stays_bounded_for_a_very_long_run():
    out = compact_browser(history(400))
    assert len(out) < 14_000
    assert "more steps in between" in out    # says that some are summarised instead of silently losing them


def test_conversation_lines_survive_like_the_default_compactor_promises():
    h = ["user: please search for phones", "assistant: ok"] + history(2)
    out = compact_browser(h)
    assert "please search for phones" in out


def test_an_llm_action_model_can_use_it_instead_of_the_default():
    seen = []
    m = LLMActionModel(lambda kind, prompt: seen.append(prompt) or json.dumps({"final": "ok"}), prompt="browser_step", compactor=compact_browser)
    m.next("find phones", history(1), [])   # `next` is dual-mode: it blocks when called from sync code
    assert "TRIED SO FAR (oldest first)" in seen[0] and "browser_open" in seen[0]


def test_the_default_compactor_is_unchanged_for_other_callers():
    seen = []
    m = LLMActionModel(lambda kind, prompt: seen.append(prompt) or json.dumps({"final": "ok"}), prompt="browser_step")
    m.next("find phones", history(1), [])   # `next` is dual-mode: it blocks when called from sync code
    assert "TRIED SO FAR (oldest first)" not in seen[0]


def test_what_the_run_was_started_with_is_shown_whole():
    """A run started on an already open browser is seeded with a RESULT line that no action produced; the model must see it."""
    h = ["RESULT Opened session s1: Shop (https://shop.example.com)"]
    assert "Opened session s1" in compact_browser(h)
    assert "Opened session s1" in compact_browser(h + [act("browser_snapshot"), res("page")])


# ---- the compact tool list ----------------------------------------------------------------------------------------------

def tool(name, props, required=(), risk="READ", desc="Does a thing. And more detail that is cut."):
    return {"name": name, "risk": risk, "description": desc, "parameters": {"properties": props, "required": list(required)}}


def test_a_tool_line_shows_name_params_risk_and_the_first_sentence():
    t = tool("browser_click", {"ref": {"type": "string"}, "session_id": {"type": "string"}}, required=["ref"], risk="WRITE_LOCAL",
             desc="Click an element by ref from the latest snapshot. Takes a moment.")
    assert compact_tools([t]) == "- browser_click(ref) [WRITE_LOCAL] Click an element by ref from the latest snapshot"


def test_optional_params_are_marked_and_defaults_and_choices_are_shown():
    t = tool("browser_snapshot", {"mode": {"enum": ["full", "tree", "diff"], "default": "full"}, "query": {"type": "string"}, "limit": {"default": 5}})
    assert compact_tools([t]).startswith("- browser_snapshot(mode=full|tree|diff?, query?, limit=5?)")


def test_session_id_is_hidden_because_the_agent_never_needs_to_choose_it():
    assert "session_id" not in compact_tools([tool("x", {"session_id": {"type": "string"}, "ref": {"type": "string"}}, required=["ref"])])


def test_a_tool_without_params_has_empty_parentheses():
    assert compact_tools([tool("browser_read", {})]).startswith("- browser_read() [READ]")


def test_the_real_browser_tool_set_is_small_enough_for_a_small_model():
    from kai.browser.agent import BROWSER_TOOLS
    from kai.browser.tools import register_browser_tools
    from kai.tools_registry import ToolRegistry

    class M:
        sessions: dict = {}
        headless = True

        def default_session(self):
            return None
    reg = ToolRegistry()
    register_browser_tools(reg, M())
    schemas = [t for t in reg.schemas(None) if t["name"] in BROWSER_TOOLS]
    old = "\n".join(f"- {t['name']} [{t['risk']}] {json.dumps(t['parameters'].get('properties', {}))}" for t in schemas)
    new = compact_tools(schemas)
    assert len(new) < 3500 and len(new) < 0.6 * len(old), (len(new), len(old))
    for needle in ("browser_type(ref, text", "submit=false?", "browser_snapshot(mode=full|tree|diff?", "browser_read()"):
        assert needle in new, needle


def test_an_llm_action_model_uses_the_renderer_it_is_given():
    seen = []
    m = LLMActionModel(lambda kind, prompt: seen.append(prompt) or json.dumps({"final": "ok"}), prompt="browser_step", tool_renderer=compact_tools)
    m.next("g", [], [tool("browser_read", {}, desc="Read the page. Extra.")])
    assert "- browser_read() [READ] Read the page" in seen[0]


def test_the_default_tool_list_is_unchanged_for_other_callers():
    seen = []
    m = LLMActionModel(lambda kind, prompt: seen.append(prompt) or json.dumps({"final": "ok"}), prompt="browser_step")
    m.next("g", [], [tool("browser_read", {"x": {"type": "string"}})])
    assert "- browser_read [READ] (x?:string) Does a thing." in seen[0]   # PT-11a: compact default (was the raw JSON schema)

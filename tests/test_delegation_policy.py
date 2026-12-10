"""PD-44 / DB-X5: choose_worker picks local loop / Claude delegate / browser / desktop, with an explanation."""
from pydantic import BaseModel

from kai.tools_registry import Risk, Tool, ToolRegistry
from kai.worker_policy import capabilities, choose_worker


class Q(BaseModel):
    q: str = ""


def reg(*names):
    r = ToolRegistry()
    for n in names:
        r.register(Tool(n, n, Q, Risk.READ, lambda q="": "ok"))
    return r


ALL = reg("browser_open", "delegate", "desktop_perceive")


def test_browser_needing_task_goes_to_browser():
    d = choose_worker("Go to the airline website and check the price of the 6pm flight", capabilities(ALL))
    assert d["worker"] == "browser" and d["why"] and not d["skipped"]


def test_code_task_goes_to_delegate():
    d = choose_worker("Refactor the whole repo to use async database calls and update the tests", capabilities(ALL))
    assert d["worker"] == "delegate" and "Claude Code" in d["why"]


def test_desktop_task_goes_to_desktop():
    d = choose_worker("Open Notepad on my computer and type the meeting notes", capabilities(ALL))
    assert d["worker"] == "desktop"


def test_plain_question_stays_local():
    d = choose_worker("What is the capital of France?", capabilities(ALL))
    assert d["worker"] == "local" and "no special tools" in d["why"].lower()


def test_unavailable_capability_is_skipped_with_a_reason():
    caps = capabilities(reg("delegate", "desktop_perceive"))     # no browser tool registered
    d = choose_worker("Search the web for the cheapest flight and book it on their website", caps)
    assert d["worker"] == "local" and d["skipped"] == [{"worker": "browser", "reason": "browser tools are not available"}]
    d2 = choose_worker("Refactor the codebase", capabilities(reg("browser_open")))
    assert d2["worker"] == "local" and d2["skipped"][0]["worker"] == "delegate"


def test_risky_wording_is_flagged_for_review():
    d = choose_worker("Open the bank website and transfer 5000 rupees to Anita", capabilities(ALL))
    assert d["worker"] == "browser" and d["needs_review"] is True and "approval" in d["why"].lower()
    assert choose_worker("Open the news website", capabilities(ALL))["needs_review"] is False


def test_capabilities_reflect_registry_and_degraded():
    r = reg("browser_open")
    assert capabilities(r) == {"local": True, "browser": True, "delegate": False, "desktop": False}

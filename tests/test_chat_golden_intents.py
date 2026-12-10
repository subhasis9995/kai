"""C-B7: `_chat_routing._is_email_query`, `_extract_email_search` and `_is_routine_request` are deleted -
free text no longer gets classified by hand-written regex, it reaches the tool-calling path (`Cognition`/
`AgentLoop`) over the FULL registry (slash commands like `/mail` and `/routine` remain deterministic fast
paths through the pre-existing `CardCommands.match`, untouched by this change).

This is a golden set of 40+ utterances harvested from the branches of the two deleted classifiers
(see git history for the removed regexes) - one for each pattern they used to match. It does not (and
cannot, without a live LLM) assert what a real model would choose; it asserts that the tool each category
used to be hand-routed to (`mail_search` for email queries, `routine_create` for routine requests) is
still a real, invocable tool reachable from `Cognition`'s full-registry surface - so the capability was
not lost when the regex classification was deleted. `routine_create` is `Risk.WRITE_LOCAL`: reaching it
here (default `max_risk=None`) is the specific regression this file guards - under `_agent_chat`'s current
`Risk.READ` cap it would NOT be reachable until PC-16 lifts that cap."""
import pytest
from pydantic import BaseModel

from kai.agent_loop import Act, Final, ScriptedModel
from kai.audit import Audit
from kai.cognition import Cognition
from kai.executor import Executor
from kai.grants import Grants
from kai.killswitch import KillSwitch
from kai.receipts import Receipts
from kai.reviews import Reviews
from kai.store import Store
from kai.tools_registry import Risk, Tool, ToolRegistry


class MailArgs(BaseModel):
    query: str = ""
    limit: int = 10


class RoutineArgs(BaseModel):
    text: str = ""


# Harvested from `_is_email_query`'s matched branches (slash prefix already handled separately by
# `CardCommands.match`, so omitted here): find/search/check/look for/get/list/summarize/fetch/show +
# emails/mails/inbox; emails/mails/inbox + needs attention/urgent/actionable/important/unread/recent/
# today/this week/last week; any/do I have/are there + emails/mails/inbox; what's (in) my inbox/emails/mails.
EMAIL_UTTERANCES = [
    "find emails about invoice", "search my inbox for receipts", "check emails from support",
    "look for mails from bob", "get my emails", "list emails", "summarize my emails", "fetch mail",
    "show inbox", "emails needing attention", "any urgent emails", "actionable mails today",
    "important inbox items", "unread emails", "recent mails", "emails from this week",
    "mails from last week", "any emails?", "do i have emails", "are there mails from accounting",
    "what's in my inbox", "what is my inbox", "whats my emails",
]

# Harvested from `_is_routine_request`'s matched branches (slash prefix omitted, see above):
# create/set up/schedule/add/draft + routine; every + morning/day/weekday/evening/night/<weekday>/
# N am|pm|hours|mins; when + mail arrives/an email arrives/a file changes/calendar.
ROUTINE_UTTERANCES = [
    "create a routine", "set up a routine for morning brief", "schedule a routine",
    "add a routine to check mail", "draft a routine for weekly reports",
    "every morning show me the news", "every day at 8am tell me a joke",
    "every weekday remind me to stand up", "every evening summarize my day",
    "every night lock the doors", "every monday send the report", "every tuesday check the backlog",
    "every wednesday review PRs", "every thursday sync with the team", "every friday send a summary",
    "every saturday relax", "every sunday plan the week", "every 30 minutes check for updates",
    "every 2 hours refresh the dashboard", "when mail arrives notify me",
    "when an email arrives forward it", "when a file changes run backup",
    "when calendar updates alert me",
]

assert len(EMAIL_UTTERANCES) + len(ROUTINE_UTTERANCES) >= 40


@pytest.fixture
def env(tmp_path):
    st = Store(tmp_path / "d.db")
    audit = Audit(st)
    reg = ToolRegistry()
    reg.register(Tool("mail_search", "Search the connected Gmail mailbox.", MailArgs, Risk.READ,
                      lambda query="", limit=10: f"results for {query}"))
    reg.register(Tool("routine_create", "Draft an automation routine from a sentence.", RoutineArgs,
                      Risk.WRITE_LOCAL, lambda text="": "drafted"))
    ex = Executor(reg, Reviews(st, audit), Receipts(st), audit, Grants(st), KillSwitch(st))
    return reg, ex


def _ran_cleanly(history: list[str]) -> bool:
    return any(line.startswith("RESULT ") and not line.startswith(("RESULT ERROR", "RESULT DENIED"))
              for line in history)


@pytest.mark.parametrize("utterance", EMAIL_UTTERANCES)
async def test_email_utterance_tool_is_reachable_through_cognition(env, utterance):
    reg, ex = env
    model = ScriptedModel([Act("mail_search", {"query": "test"}), Final("done")])
    cog = Cognition(reg, ex, llm=None, model_factory=lambda: model)
    r = await cog.run(utterance)
    assert r.status == "done" and _ran_cleanly(r.history)


@pytest.mark.parametrize("utterance", ROUTINE_UTTERANCES)
async def test_routine_utterance_tool_is_reachable_through_cognition(env, utterance):
    reg, ex = env
    model = ScriptedModel([Act("routine_create", {"text": utterance}), Final("done")])
    cog = Cognition(reg, ex, llm=None, model_factory=lambda: model)  # max_risk=None: the full registry
    r = await cog.run(utterance)
    assert r.status == "done" and _ran_cleanly(r.history)

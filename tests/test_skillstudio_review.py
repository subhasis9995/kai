"""PSK-14: an independent Claude review plus the bounded author -> lint -> review -> revise loop."""
import json

import pytest
from tests.test_skillstudio_author import good

from kai.errors import ProviderDown
from kai.onebrain.catalog import Capability, Catalog
from kai.skillstudio.review import Review, author_with_review, review_skill

CAT = Catalog([Capability("mail_search", description="search mail", risk="READ"), Capability("mail_send", description="send mail", risk="WRITE_EXTERNAL")])
PASS = {"verdict": "pass", "unmet_requirements": [], "ambiguities": [], "risky_steps": [], "suggested_fixes": []}
FAIL = {"verdict": "fail", "unmet_requirements": ["does not list blockers"], "ambiguities": ["step 2"], "risky_steps": [], "suggested_fixes": ["add blockers"]}


class Ask:
    """Replies per kind, in order; the last one repeats."""
    def __init__(self, author=(), review=()):
        self.q = {"skill_author": list(author), "skill_review": list(review)}
        self.calls = []

    async def __call__(self, kind, prompt, **kw):
        self.calls.append((kind, prompt, kw))
        n = sum(1 for c in self.calls if c[0] == kind)
        lst = self.q[kind]
        r = lst[min(n - 1, len(lst) - 1)]
        if isinstance(r, Exception):
            raise r
        return r if isinstance(r, str) else json.dumps(r)

    def kinds(self):
        return [c[0] for c in self.calls]


async def test_review_pass_and_fail_parse():
    d = (await author_with_review(Ask([good()], [PASS]), "r", CAT)).draft
    ask = Ask(review=[FAIL])
    rv = await review_skill(ask, "make a standup skill", d, "(no findings)")
    assert isinstance(rv, Review) and not rv.passed and rv.unmet_requirements == ["does not list blockers"] and "add blockers" in rv.notes()
    k, prompt, kw = ask.calls[0]
    assert k == "skill_review" and kw["ref"] == "skill:standup-summary"
    assert "<user_request>" in prompt and "<draft>" in prompt and "make a standup skill" in prompt


async def test_a_pass_verdict_with_unmet_requirements_is_still_a_fail():
    d = (await author_with_review(Ask([good()], [PASS]), "r", CAT)).draft
    rv = await review_skill(Ask(review=[dict(PASS, unmet_requirements=["x"])]), "r", d, "")
    assert not rv.passed


async def test_review_repairs_once_then_gives_up():
    d = (await author_with_review(Ask([good()], [PASS]), "r", CAT)).draft
    ask = Ask(review=["not json", PASS])
    assert (await review_skill(ask, "r", d, "")).passed and len(ask.calls) == 2
    ask = Ask(review=["no", "still no"])
    rv = await review_skill(ask, "r", d, "")
    assert not rv.passed and "could not be read" in rv.notes()      # an unreadable review is never a pass


async def test_clean_first_draft_takes_one_author_and_one_review_call():
    ask = Ask([good()], [PASS])
    res = await author_with_review(ask, "make a standup skill", CAT)
    assert res.resolved and res.rounds == 0 and ask.kinds() == ["skill_author", "skill_review"]
    assert res.lint.ok and res.review.passed


async def test_lint_errors_are_fixed_before_a_review_is_paid_for():
    bad = good(tools=["ghost"])
    ask = Ask([bad, good()], [PASS])
    res = await author_with_review(ask, "r", CAT)
    assert res.resolved and res.rounds == 1 and ask.kinds() == ["skill_author", "skill_author", "skill_review"]
    assert "TOOL_UNKNOWN" in ask.calls[1][1] and "Mode: revise" in ask.calls[1][1]


async def test_review_failure_triggers_a_revision_with_its_notes():
    ask = Ask([good(), good(body="1. Read.\n2. List done, next, blockers.\n3. Ask the user if unsure.")], [FAIL, PASS])
    res = await author_with_review(ask, "r", CAT)
    assert res.resolved and res.rounds == 1
    assert "does not list blockers" in ask.calls[2][1]
    assert "blockers" in res.draft.body


async def test_two_failed_revisions_return_unresolved_with_the_issues_visible():
    ask = Ask([good()], [FAIL])
    res = await author_with_review(ask, "r", CAT, max_rounds=2)
    assert not res.resolved and res.rounds == 2
    assert ask.kinds().count("skill_author") == 3 and ask.kinds().count("skill_review") == 3
    assert "does not list blockers" in res.issues()


async def test_unfixed_lint_errors_stay_visible_when_rounds_run_out():
    ask = Ask([good(tools=["ghost"])], [PASS])
    res = await author_with_review(ask, "r", CAT, max_rounds=1)
    assert not res.resolved and res.review is None and "TOOL_UNKNOWN" in res.issues()
    assert "skill_review" not in ask.kinds()


async def test_claude_down_propagates():
    with pytest.raises(ProviderDown):
        await author_with_review(Ask([ProviderDown("down")]), "r", CAT)


async def test_editing_keeps_the_name_and_allows_it_to_exist():
    cur = "---\nname: standup-summary\n---\n1. old\n"
    ask = Ask([good(name="whatever")], [PASS])
    res = await author_with_review(ask, "r", CAT, current=cur, change="add blockers", name="standup-summary",
                                   existing={"standup-summary": "summarise standup"})
    assert res.resolved and res.draft.name == "standup-summary"

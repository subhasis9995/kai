import pytest

from kai.audit import Audit
from kai.automation.ideas import Ideas
from kai.store import Store


class Clock:
    def __init__(self, t="2026-09-28T06:00:00Z"):
        self.t = t

    def __call__(self):
        import datetime as dt
        return dt.datetime.fromisoformat(self.t)


@pytest.fixture
def st(tmp_path):
    return Store(tmp_path / "ideas.db")


def test_needs_reply_filters_automated_senders():
    # Bots, notifications, no-reply
    assert not Ideas._needs_reply({"from": "no-reply@github.com", "subject": "New commit", "snippet": "A new commit was pushed"})
    assert not Ideas._needs_reply({"from": "GitHub Alerts <alerts@github.com>", "subject": "Security issue", "snippet": "Dependabot alert"})
    assert not Ideas._needs_reply({"from": "Updates <updates@slack.com>", "subject": "Daily digest", "snippet": "Here is what happened"})
    assert not Ideas._needs_reply({"from": "billing@aws.amazon.com", "subject": "Invoice ready", "snippet": "Your invoice for September"})
    assert not Ideas._needs_reply({"from": "Support <support@service.com>", "subject": "Ticket #1234", "snippet": "Ticket received"})
    assert not Ideas._needs_reply({"from": "mailer-daemon@googlemail.com", "subject": "Failure", "snippet": "Delivery failed"})
    assert not Ideas._needs_reply({"from": "newsletter@morningbrew.com", "subject": "Daily brew", "snippet": "Good morning!"})


def test_needs_reply_filters_bulk_and_automated_headers():
    # List-Unsubscribe header
    assert not Ideas._needs_reply({
        "from": "alice@newsletter.example",
        "subject": "Weekly Tech",
        "snippet": "Check out this AI article",
        "list_unsubscribe": "<mailto:unsub@example.com>",
    })
    # Auto-submitted header
    assert not Ideas._needs_reply({
        "from": "colleague@corp.example",
        "subject": "Out of Office",
        "snippet": "I am currently away from my desk.",
        "auto_submitted": "auto-replied",
    })
    # Precedence bulk/list
    assert not Ideas._needs_reply({
        "from": "user@community.org",
        "subject": "Community digest",
        "snippet": "Weekly topics",
        "precedence": "bulk",
    })


def test_needs_reply_filters_muted_senders():
    mute_list = ["annoying@example.com", "spammer.org"]
    assert not Ideas._needs_reply({"from": "Annoying Person <annoying@example.com>", "subject": "Hi", "snippet": "Are you there?"}, mute_list=mute_list)
    assert not Ideas._needs_reply({"from": "Sales <sales@spammer.org>", "subject": "Special deal", "snippet": "Buy now?"}, mute_list=mute_list)
    # Unmuted sender passes
    assert Ideas._needs_reply({"from": "partner@vendor.com", "subject": "Contract", "snippet": "Can we sign today?"}, mute_list=mute_list)


def test_needs_reply_filters_conversational_closure():
    # Courtesy closures without questions
    assert not Ideas._needs_reply({"from": "Bob <bob@corp.example>", "subject": "Lunch", "snippet": "Thanks!"})
    assert not Ideas._needs_reply({"from": "Bob <bob@corp.example>", "subject": "Lunch", "snippet": "Sounds good, see you then."})
    assert not Ideas._needs_reply({"from": "Bob <bob@corp.example>", "subject": "Lunch", "snippet": "Got it, thank you."})
    assert not Ideas._needs_reply({"from": "Bob <bob@corp.example>", "subject": "Lunch", "snippet": "Noted."})
    # But if there is a question, keep it
    assert Ideas._needs_reply({"from": "Bob <bob@corp.example>", "subject": "Lunch", "snippet": "Thanks! Are we still meeting at 1pm?"})


def test_needs_reply_accepts_genuine_inquiries():
    assert Ideas._needs_reply({
        "from": "Sarah <sarah@client.example>",
        "subject": "Proposal feedback",
        "snippet": "Could you review the changes and let me know your thoughts by 5pm?",
        "last_from_me": False,
    })


async def test_ideas_refresh_respects_mail_mute_setting(st):
    await st.a.set_setting("ideas.mail_mute", ["muted@example.com"])
    threads = [
        {"thread_id": "m1", "from": "muted@example.com", "subject": "Review request", "snippet": "Please check this?", "last_from_me": False},
        {"thread_id": "m2", "from": "real@example.com", "subject": "Urgent bug", "snippet": "Can you check the server?", "last_from_me": False},
    ]
    ideas = Ideas(st, sources={"mail": lambda: threads}, audit=Audit(st), clock=Clock())
    new = await ideas.refresh()
    assert [i["dedupe"] for i in new] == ["mail:m2"]


async def test_idea_source_protocol_and_fn_adapter(st):
    from kai.automation.ideas import FnIdeaSource

    s_disabled = FnIdeaSource("disabled", "test", lambda: ["bad"], lambda data: [{"title": "bad", "kind": "test", "dedupe": "d1"}], enabled_fn=lambda: False)
    s_enabled = FnIdeaSource("enabled", "test", lambda: ["good"], lambda data: [{"title": "good", "kind": "test", "dedupe": "d2"}], enabled_fn=lambda: True)

    ideas = Ideas(st, sources=[s_disabled, s_enabled], audit=Audit(st), clock=Clock())
    cands = await ideas.candidates()
    assert [c["dedupe"] for c in cands] == ["d2"]


async def test_failing_source_does_not_block_healthy_sources(st):
    from kai.automation.ideas import FnIdeaSource

    def fail():
        raise RuntimeError("source exploded")

    s_bad = FnIdeaSource("bad_source", "test", fail, lambda data: [], enabled_fn=lambda: True)
    s_good = FnIdeaSource("good_source", "test", lambda: ["ok"], lambda data: [{"title": "fine", "kind": "test", "dedupe": "ok-1"}], enabled_fn=lambda: True)

    ideas = Ideas(st, sources=[s_bad, s_good], audit=Audit(st), clock=Clock())
    cands = await ideas.candidates()
    assert [c["dedupe"] for c in cands] == ["ok-1"]


async def test_custom_idea_source_class(st):
    class CustomSource:
        name = "custom"
        kind = "mcp"

        def enabled(self) -> bool:
            return True

        async def fetch(self):
            return [{"id": "issue-42", "title": "Stale issue"}]

        def parse(self, data):
            return [{"title": f"Review {d['title']}", "kind": "mcp", "dedupe": f"mcp:{d['id']}"} for d in data]

    ideas = Ideas(st, sources=[CustomSource()], audit=Audit(st), clock=Clock())
    cands = await ideas.candidates()
    assert [c["dedupe"] for c in cands] == ["mcp:issue-42"]


async def test_ideas_stay_out_of_the_inbox(st):
    """Suggestions live on Today; the inbox holds alerts only."""
    from kai.automation.ideas import FnIdeaSource
    from kai.automation.inbox import CATEGORIES, Inbox

    inbox = Inbox(st)
    s = FnIdeaSource("test", "test", lambda: ["item-1"], lambda data: [{"title": "Important Idea", "body": "Do this today", "kind": "goal", "dedupe": "goal:item-1"}])
    ideas = Ideas(st, sources=[s], audit=Audit(st), clock=Clock())

    assert len(await ideas.refresh()) == 1
    assert inbox.list() == [] and "idea" not in CATEGORIES

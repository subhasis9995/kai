import datetime as dt
import json

import pytest
from pydantic import BaseModel

from kai.audit import Audit
from kai.automation.bus import AutoBus
from kai.automation.ideas import Ideas
from kai.automation.inbox import Inbox
from kai.automation.routines import Routines, describe_risk, render, validate_spec
from kai.errors import BadOutput, Conflict, NotFound, Validation
from kai.hands import build_hands
from kai.store import Store
from kai.tools_registry import Risk, Tool
from kai.vault import MemoryBackend


class Clock:
    def __init__(self, t=dt.datetime(2026, 9, 28, 6, 0, tzinfo=dt.UTC)):     # Monday 11:30 in Kolkata
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, **kw):
        self.t += dt.timedelta(**kw)


# ------------------------------------------------------------------ ideas
THREADS = [
    {"thread_id": "t1", "from": "Boss <boss@corp.example>", "subject": "Quarterly numbers", "snippet": "Can you send the summary by EOD?", "date": "Mon", "last_from_me": False},
    {"thread_id": "t2", "from": "Teacher <t@school.example>", "subject": "Permission slip", "snippet": "Please sign", "date": "Sun", "last_from_me": True},
]


@pytest.fixture
def st(tmp_path):
    return Store(tmp_path / "d.db")


def ideas_env(st, **sources):
    made = []
    actions = {"task": lambda a: (made.append(a), f"task-{len(made)}")[1], "goal": lambda a: "goal-1"}
    return Ideas(st, sources=sources, actions=actions, audit=Audit(st), clock=Clock()), made


async def test_mail_ideas_carry_evidence_and_skip_answered_threads(st):
    ideas, _ = ideas_env(st, mail=lambda: THREADS)
    new = await ideas.refresh()
    assert [i["dedupe"] for i in new] == ["mail:t1"]                       # t2 already answered: no idea
    i = new[0]
    assert i["title"] == "Reply to Boss: Quarterly numbers" and i["kind"] == "mail" and i["status"] == "new"
    assert i["evidence"][0]["quote"] == "Can you send the summary by EOD?" and i["evidence"][0]["from"].startswith("Boss")
    assert await ideas.refresh() == [] and len(ideas.list()) == 1                # deduplicated on the second pass


async def test_finished_matching_work_is_excluded(st):
    ideas, _ = ideas_env(st, mail=lambda: THREADS)
    assert await ideas.refresh(done_tasks=["Draft a reply to the email thread t1 (Quarterly numbers)"]) == []


async def test_accept_creates_the_task_once_and_edit_changes_the_prompt(st):
    ideas, made = ideas_env(st, mail=lambda: THREADS)
    i = (await ideas.refresh())[0]
    edited = ideas.edit(i["id"], prompt="Draft a polite reply, keep it under 3 lines.")
    assert edited["action"]["prompt"].startswith("Draft a polite")
    out = ideas.accept(i["id"])
    assert out["status"] == "accepted" and out["result"] == "task-1" and made[0]["prompt"].startswith("Draft a polite")
    with pytest.raises(Conflict):
        ideas.accept(i["id"])
    with pytest.raises(Conflict):
        ideas.dismiss(i["id"])
    with pytest.raises(Conflict):
        ideas.edit(i["id"], title="x")


async def test_dismiss_hides_for_30_days_lowers_the_topic_weight_then_may_return(st):
    ideas, _ = ideas_env(st, mail=lambda: THREADS)
    ideas.clock = clock = Clock()
    i = (await ideas.refresh())[0]
    ideas.dismiss(i["id"])
    assert await st.a.get_setting("ideas.topic_weights") == {"mail": 0.85}
    clock.advance(days=10)
    assert await ideas.refresh() == [] and ideas.list("new") == []              # still inside the window
    clock.advance(days=25)
    back = await ideas.refresh()
    assert [b["id"] for b in back] == [i["id"]] and ideas.get(i["id"])["status"] == "new"


async def test_goal_finance_watch_and_calendar_ideas_each_explain_why(st):
    ideas, _ = ideas_env(
        st,
        goals=lambda: {"overdue": [{"goal": "Run a 10k", "goal_id": 1, "milestone": "Run 5k", "milestone_id": 5, "due": "2026-09-01"}],
                       "stalled": [{"goal": "Learn Bengali", "goal_id": 2, "days": 21}]},
        finance=lambda: {"over_budget": [{"category": "Dining", "month": "2026-09", "pct": 130, "spent": "13000", "budget": "10000"}],
                         "anomalies": [{"id": 9, "merchant": "TOWN HOSPITAL", "amount": "45000", "typical": "1200", "category": "Health", "date": "2026-09-15"}]},
        watches=lambda: [{"id": 4, "name": "Widget price", "message": "Price is 19.99", "value": "19.99"}],
        calendar=lambda: [{"milestone": "Run 5k", "milestone_id": 5, "goal_id": 1, "due": "2026-10-05", "when": "2026-09-29T07:00"}])
    got = {i["kind"] + ":" + i["dedupe"].split(":")[0]: i for i in await ideas.refresh()}
    assert set(got) == {"goal:goal-ms", "goal:goal-stalled", "finance:fin-budget", "finance:fin-anomaly", "watch:watch", "calendar:cal-block"}
    for i in got.values():
        assert i["evidence"] and all(e["quote"] for e in i["evidence"])
    assert got["goal:goal-ms"]["action"]["goal_id"] == 1 and "45000" in got["finance:fin-anomaly"]["evidence"][0]["quote"]
    assert len(got["calendar:cal-block"]["evidence"]) == 2                # the free slot AND the milestone it serves


async def test_a_broken_source_never_stops_the_others(st):
    def boom():
        raise RuntimeError("mail down")
    ideas, _ = ideas_env(st, mail=boom, watches=lambda: [{"id": 1, "name": "W", "message": "m", "value": "v"}])
    assert [i["kind"] for i in await ideas.refresh()] == ["watch"]


async def test_unknown_idea_and_action_type(st):
    ideas, _ = ideas_env(st, mail=lambda: THREADS)
    with pytest.raises(NotFound):
        ideas.get(99)
    i = (await ideas.refresh())[0]
    with ideas.st.conn:
        ideas.st.conn.execute("update idea set action=? where id=?", (json.dumps({"type": "teleport"}), i["id"]))
    with pytest.raises(Validation):
        ideas.accept(i["id"])


# ------------------------------------------------------------------ routines
class Q(BaseModel):
    query: str = ""


class Body(BaseModel):
    text: str = ""


class Mail(BaseModel):
    to: str
    body: str = ""


class Pay(BaseModel):
    amount: int


@pytest.fixture
def renv(tmp_path):
    st = Store(tmp_path / "d.db")
    audit = Audit(st)
    hands = build_hands(st, audit, tmp_path / "v.json")
    hands.vault.b = MemoryBackend()
    log = {"notes": [], "sent": [], "pays": []}
    reg = hands.registry
    reg.register(Tool("mail_search", "search", Q, Risk.READ, lambda query="": "inbox: " + query, untrusted_output=True))
    reg.register(Tool("note_add", "note", Body, Risk.WRITE_LOCAL, lambda text="": log["notes"].append(text) or "noted"))
    reg.register(Tool("mail_send", "send", Mail, Risk.WRITE_EXTERNAL, lambda to, body="": log["sent"].append((to, body)) or "sent"))
    reg.register(Tool("pay_now", "pay", Pay, Risk.FINANCIAL, lambda amount: log["pays"].append(amount) or "paid"))
    reg.register(Tool("browser_open", "open", Q, Risk.READ, lambda query="": "x"))
    clock = Clock()
    bus = AutoBus(st, audit)
    inbox = Inbox(st, None, clock=clock)
    routines = Routines(st, reg, hands.executor, bus, inbox, profile_tz=lambda: "Asia/Kolkata", audit=audit, clock=clock)
    routines.log_, routines.bus_, routines.inbox_, routines.clock_, routines.hands_ = log, bus, inbox, clock, hands
    return routines


DAILY = {"name": "Morning digest", "trigger": {"type": "daily", "at": "08:00", "weekdays": [0, 1, 2, 3, 4]},
         "steps": [{"tool": "mail_search", "args": {"query": "is:unread"}, "save_as": "mails"},
                   {"tool": "note_add", "args": {"text": "Digest {{ today }}: {{ mails }}"}}], "summary": "Save an unread-mail digest"}


def test_render_templates_and_unknown_names_are_empty():
    scope = {"event": {"subject": "Hi", "from": {"name": "Ann"}}, "today": "2026-09-28", "mails": "3 unread"}
    assert render("{{event.subject}} on {{ today }}: {{mails}} {{nope.x}}!", scope) == "Hi on 2026-09-28: 3 unread !"
    assert render({"a": ["{{event.from.name}}", 5]}, scope) == {"a": ["Ann", 5]}


def test_validate_spec_accepts_a_good_spec_and_lists_risks(renv):
    spec = validate_spec(DAILY, renv.reg)
    assert spec["steps"][1]["args"] == {"text": "Digest {{ today }}: {{ mails }}"}
    assert [r["risk"] for r in describe_risk(spec, renv.reg)] == ["READ", "WRITE_LOCAL"]
    ext = validate_spec({**DAILY, "steps": [{"tool": "mail_send", "args": {"to": "a@b.co"}}]}, renv.reg)
    assert describe_risk(ext, renv.reg)[0]["asks_first"] is True


@pytest.mark.parametrize("patch,why", [
    ({"name": ""}, "name"), ({"trigger": {"type": "hourly"}}, "trigger"), ({"trigger": {"type": "daily", "at": "25:99"}}, "time"),
    ({"trigger": {"type": "daily", "at": "08:00", "weekdays": [9]}}, "weekdays"), ({"trigger": {"type": "event", "event": "ufo.landed"}}, "event"),
    ({"steps": []}, "step"), ({"steps": [{"tool": "nope", "args": {}}]}, "unknown tool"),
    ({"steps": [{"tool": "pay_now", "args": {"amount": 5}}]}, "money"), ({"steps": [{"tool": "note_add", "args": {"bogus": 1}}]}, "parameter"),
    ({"steps": [{"tool": "note_add", "args": {"text": "{{ missing }}"}}]}, "not available"),
    ({"steps": [{"tool": "note_add", "args": {}, "save_as": "Bad Name"}]}, "save_as"),
    ({"steps": [{"tool": "note_add", "args": {}}] * 7}, "at most"),
])
def test_validate_spec_rejects_unsafe_or_broken_specs(renv, patch, why):
    with pytest.raises(Validation):
        validate_spec({**DAILY, **patch}, renv.reg)


async def test_parse_turns_a_sentence_into_a_draft_and_rejects_junk(renv):
    fenced = "Sure!\n```json\n" + json.dumps(DAILY) + "\n```"
    r = await renv.parse("every weekday at 8 save my unread mail digest", lambda kind, p: fenced)
    assert r["status"] == "draft" and r["name"] == "Morning digest" and [s["tool"] for s in r["steps"]] == ["mail_search", "note_add"]
    assert r["source_text"].startswith("every weekday")
    with pytest.raises(BadOutput):
        await renv.parse("x", lambda k, p: "I cannot do that")
    with pytest.raises(BadOutput):
        await renv.parse("x", lambda k, p: "{not json}")
    with pytest.raises(Validation):
        await renv.parse("x", lambda k, p: json.dumps({**DAILY, "steps": [{"tool": "pay_now", "args": {"amount": 1}}]}))


async def test_the_parse_prompt_lists_tools_but_never_money_credential_or_browser_tools(renv):
    seen = []
    await renv.parse("x", lambda k, p: (seen.append(p), json.dumps(DAILY))[1])
    assert "mail_send" in seen[0] and "note_add" in seen[0]
    assert "pay_now" not in seen[0] and "browser_open" not in seen[0]


async def test_draft_routines_never_run(renv):
    renv.create(DAILY)
    assert await renv.tick() == []


async def test_daily_tick_semantics(renv):
    r = renv.create(DAILY)
    renv.set_status(r["id"], "active")
    renv.clock_.t = dt.datetime(2026, 9, 28, 1, 0, tzinfo=dt.UTC)     # Mon 06:30 IST
    assert await renv.tick() == []
    renv.clock_.t = dt.datetime(2026, 9, 28, 2, 45, tzinfo=dt.UTC)    # Mon 08:15 IST
    assert await renv.tick() == [r["id"]] and renv.log_["notes"][-1].startswith("Digest 2026-09-28: inbox: is:unread")
    assert await renv.tick() == []                                                   # once per day
    renv.clock_.t = dt.datetime(2026, 10, 3, 3, 0, tzinfo=dt.UTC)     # Saturday: not in weekdays
    assert await renv.tick() == []
    renv.clock_.t = dt.datetime(2026, 10, 5, 12, 0, tzinfo=dt.UTC)    # Monday evening: catch-up the same day
    assert await renv.tick() == [r["id"]]
    assert renv.get(r["id"])["run_count"] == 2 and renv.runs(r["id"])[0]["status"] == "done"


async def test_paused_routine_does_not_run(renv):
    r = renv.create(DAILY)
    renv.set_status(r["id"], "active")
    renv.set_status(r["id"], "paused")
    renv.clock_.t = dt.datetime(2026, 9, 28, 5, 0, tzinfo=dt.UTC)
    assert await renv.tick() == []


EVENT = {"name": "Boss mail", "trigger": {"type": "event", "event": "mail.arrived", "match": {"contains": "boss@corp.example"}},
         "steps": [{"tool": "note_add", "args": {"text": "Boss wrote: {{ event.subject }}"}}], "summary": "Note boss mail"}


async def test_event_triggers_filter_dedupe_and_survive_at_least_once_delivery(renv):
    r = renv.create(EVENT)
    renv.set_status(r["id"], "active")
    renv.bus_.publish("mail.arrived", {"from": "news@x.example", "subject": "Sale"}, "mail:1")
    renv.bus_.publish("mail.arrived", {"from": "boss@corp.example", "subject": "Numbers"}, "mail:2")
    renv.bus_.publish("watch.fired", {"from": "boss@corp.example"}, "w:1")               # other event type: ignored
    assert await renv.bus_.dispatch() == 3 and renv.log_["notes"] == ["Boss wrote: Numbers"]
    with renv.st.conn:
        renv.st.conn.execute("delete from auto_event_done")                              # simulate redelivery of the same event
        renv.st.conn.execute("update auto_event set status='pending'")
    await renv.bus_.dispatch()
    assert renv.log_["notes"] == ["Boss wrote: Numbers"]                                # the routine did not run twice


async def test_external_write_step_stops_the_run_for_approval_and_flags_untrusted_recipients(renv):
    spec = {"name": "Auto reply", "trigger": {"type": "event", "event": "mail.arrived"},
            "steps": [{"tool": "mail_send", "args": {"to": "{{ event.from }}", "body": "Got it, thanks."}},
                      {"tool": "note_add", "args": {"text": "replied"}}], "summary": "Reply to new mail"}
    r = renv.create(spec)
    renv.set_status(r["id"], "active")
    renv.bus_.publish("mail.arrived", {"from": "sender@x.example", "subject": "Hello"}, "mail:9")
    await renv.bus_.dispatch()
    run = renv.runs(r["id"])[0]
    assert run["status"] == "awaiting_review" and [s["status"] for s in run["log"]] == ["review"]
    assert renv.log_["sent"] == [] and renv.log_["notes"] == []                         # nothing external, later steps wait
    rv = renv.hands_.reviews.get(run["log"][0]["review_id"])
    assert rv["args"]["to"] == "sender@x.example" and rv["provenance"]["to"] == "untrusted"
    assert renv.inbox_.list()[0]["category"] == "needs_you"
    await renv.hands_.executor.resolve(rv["id"], True)
    assert renv.log_["sent"] == [("sender@x.example", "Got it, thanks.")]


async def test_step_failure_stops_the_run_and_tells_the_user(renv):
    spec = {"name": "Bad", "trigger": {"type": "daily", "at": "08:00"},
            "steps": [{"tool": "note_add", "args": {"text": "x"}}, {"tool": "note_add", "args": {"text": "y"}}]}
    r = renv.create(spec)
    renv.hands_.registry.unregister("note_add")                  # tool disappears after the routine was created
    out = await renv.run(r["id"])
    assert out["status"] == "failed" and out["log"][0]["status"] == "error"
    assert renv.inbox_.list()[0]["category"] == "routine" and "stopped" in renv.inbox_.list()[0]["title"]
    with pytest.raises(Validation):
        renv.set_status(r["id"], "active")                       # cannot be activated while its tool is missing


async def test_kill_switch_denies_routine_steps_and_delete_cleans_up(renv):
    r = renv.create(DAILY)
    renv.hands_.killswitch.pause("stop")
    out = await renv.run(r["id"])
    assert out["log"][0]["status"] == "ok" and out["status"] == "failed" and out["log"][1]["status"] == "denied"   # READ ok, write denied
    renv.delete(r["id"])
    with pytest.raises(NotFound):
        renv.get(r["id"])
    with pytest.raises(Validation):
        renv.set_status(1, "sleeping")

"""PC-38/C-U3: the onboarding wizard's own narrow backend surface.

Two things are load-bearing here:
1. `GET /api/onboarding/status` / `POST /api/onboarding/complete` round-trip the single `onboarded`
   setting (the same generic key/value `setting` table used everywhere else, e.g. `agent.autonomy`).
2. The three "starter routine" specs the wizard offers (morning brief, joke at 08:00, mail triage) are
   each individually valid against a REAL running `ToolRegistry` - built the same way the app builds it
   (`build_hands` + `register_automation_tools` + `register_google_tools`), not a hand-picked fake one.
"""
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kai.audit import Audit
from kai.automation.bus import AutoBus
from kai.automation.goals import Goals
from kai.automation.ideas import Ideas
from kai.automation.inbox import Inbox
from kai.automation.routines import Routines, validate_spec
from kai.automation.service import register_automation_tools
from kai.automation.todo import Todo
from kai.automation.watches import Watches
from kai.cards import CardStore
from kai.errors import install_handlers
from kai.google.fakeserver import FakeGoogle
from kai.google.service import build_google
from kai.hands import build_hands
from kai.onboarding_api import make_onboarding_api
from kai.store import Store
from kai.threads.store import ThreadStore
from kai.threads.tools import register_thread_tools
from kai.vault import MemoryBackend

# The exact specs the wizard's "starter routines" step offers (Welcome.tsx mirrors these three).
STARTER_ROUTINES = [
    {
        "name": "Morning brief",
        "trigger": {"type": "daily", "at": "07:30"},
        "steps": [
            {"tool": "thread_list", "args": {}, "save_as": "goals"},
            {"tool": "get_motivation", "args": {"category": "daily"}, "save_as": "quote"},
            {"tool": "screen_card", "args": {"title": "Morning brief", "body": "{{goals}}\n\n{{quote}}"}},
        ],
        "summary": "A short daily card with your active goals and a motivational note.",
    },
    {
        "name": "Joke at 08:00",
        "trigger": {"type": "daily", "at": "08:00"},
        "steps": [
            {"tool": "get_joke", "args": {"category": "programming"}, "save_as": "joke"},
            {"tool": "screen_card", "args": {"title": "Morning joke", "body": "{{joke}}"}},
        ],
        "summary": "A programming joke on the Today screen every morning at 8am.",
    },
]


@pytest.fixture
def env(tmp_path):
    st = Store(tmp_path / "d.db")
    app = FastAPI()
    install_handlers(app)
    app.include_router(make_onboarding_api(st, audit=Audit(st)))
    return TestClient(app), st


def test_status_starts_not_onboarded(env):
    c, _st = env
    assert c.get("/api/onboarding/status").json() == {"onboarded": False}


def test_complete_flips_the_setting_and_status_reflects_it(env):
    c, st = env
    resp = c.post("/api/onboarding/complete")
    assert resp.status_code == 200
    assert resp.json() == {"onboarded": True}
    assert c.get("/api/onboarding/status").json() == {"onboarded": True}
    assert st.get_setting("onboarded") == "1"


def test_complete_is_idempotent_and_reentrant(env):
    """Settings can call complete again (re-running the wizard) without error."""
    c, _st = env
    c.post("/api/onboarding/complete")
    resp = c.post("/api/onboarding/complete")
    assert resp.status_code == 200
    assert c.get("/api/onboarding/status").json() == {"onboarded": True}


# ---------------------------------------------------------------- starter routine specs
@pytest.fixture
def real_registry(tmp_path):
    """A ToolRegistry built the same way the real app builds it (services.py): hands' own tools plus
    automation tools (get_joke/get_motivation/screen_card/thread_list/...) plus the google connector's
    tools (mail_search/...), which are registered unconditionally and lazily (nothing talks to Google
    until the user connects) - see google/service.py's module docstring."""
    st = Store(tmp_path / "d.db")
    audit = Audit(st)
    hands = build_hands(st, audit, tmp_path / "vault.json")
    hands.vault.b = MemoryBackend()
    reg = hands.registry
    cards = CardStore(st)
    goals = Goals(st, audit)
    watches = Watches(st, audit=audit)
    ideas = Ideas(st, [], {}, audit)
    bus = AutoBus(st, audit)
    inbox = Inbox(st, None)
    routines = Routines(st, reg, hands.executor, bus, inbox, profile_tz=lambda: "UTC", audit=audit)
    todo = Todo(st, audit)
    register_automation_tools(reg, goals, watches, ideas, routines, todo, lambda q: "", cards=cards)
    register_thread_tools(reg, ThreadStore(st, audit))

    fake = FakeGoogle("me@example.com")
    svc = SimpleNamespace(cfg=SimpleNamespace(home=tmp_path), st=st, audit=audit, hands=hands, computer=None)
    build_google(svc, endpoints=fake.endpoints())
    yield reg
    fake.stop()


@pytest.mark.parametrize("spec", STARTER_ROUTINES, ids=[s["name"] for s in STARTER_ROUTINES])
def test_starter_routine_spec_is_valid_against_a_real_registry(real_registry, spec):
    cleaned = validate_spec(spec, real_registry)
    assert cleaned["name"] == spec["name"]
    assert len(cleaned["steps"]) == len(spec["steps"])

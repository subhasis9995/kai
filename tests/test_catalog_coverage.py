"""PCH-02 guard: what chat can reach, measured on the PRODUCTION wiring (services + real registry), not the curated cards alone.

- every curated card is backed by a registered tool, a host-wired capability, or an honest probe reason (ADR-008 D5)
- every user-facing registry tool has a curated card (or is a deliberate loop-only part of a family)
- every skill lists only tools that exist"""
import dataclasses

import pytest

from kai.onebrain.catalog import CARDS, LOOP_ONLY, LOOP_ONLY_PREFIXES, NON_TOOL, skill_cards
from kai.paths import resource_root

NOT_REGISTERED = "tool not registered (not connected or not installed)"


@pytest.fixture(scope="module")
def prod(tmp_path_factory):
    from kai.config import load_config
    from kai.services import _catalog, get_services
    from kai.store import Store

    home = tmp_path_factory.mktemp("home")
    cfg = dataclasses.replace(load_config(), home=home, claude_bin="definitely-not-a-real-claude-binary")
    svc = get_services(cfg, Store(home / "k.db"))
    return svc, _catalog(svc, cfg)


def test_no_card_points_at_a_tool_that_production_never_registers(prod):
    _, cat = prod
    ghost = [c.name for c in cat.all() if c.name in CARDS and not c.healthy and c.reason == NOT_REGISTERED]
    allowed = {n for n in ghost if n.startswith(("mail_", "cal_"))}   # Google not connected in a fresh install
    assert sorted(set(ghost) - allowed) == [], "card for a tool no code path registers"


def test_every_user_facing_tool_has_a_card(prod):
    svc, _ = prod
    uncarded = sorted(t.name for t in svc.hands.registry.list()
                      if t.name not in CARDS and "internal" not in (t.tags or ())
                      and t.name not in LOOP_ONLY and not t.name.startswith(LOOP_ONLY_PREFIXES))
    assert uncarded == [], "add a card in onebrain/catalog.py (triggers + examples) or list it as loop-only"


def test_host_hands_are_wired(prod):
    svc, cat = prod
    names = {t.name for t in svc.hands.registry.list()}
    import os
    if os.name == "nt":
        assert {"host_query", "host_shell"} <= names
        assert cat.get("host_query").healthy and cat.get("code_task").healthy


def test_every_skill_lists_real_tools(prod):
    svc, _ = prod
    names = {t.name for t in svc.hands.registry.list()} | set(NON_TOOL) | set(CARDS)
    bad = {c.name: [t for t in c.tools if t not in names] for c in skill_cards(resource_root() / "src" / "ai" / "skills")}
    assert {k: v for k, v in bad.items() if v} == {}


def test_skill_triggers_compile():
    import re
    for c in skill_cards(resource_root() / "src" / "ai" / "skills"):
        for t in c.triggers:
            re.compile(t)

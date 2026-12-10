import itertools

import pytest
from pydantic import BaseModel

from kai.policy import ALLOW, DENY, REVIEW, Ctx, decide
from kai.tools_registry import Risk, Tool

pytestmark = pytest.mark.fast


class P(BaseModel):
    pass


def T(risk, tags=()):
    return Tool("t", "d", P, risk, lambda: None, tags=tuple(tags))


def test_read_allowed_even_when_tainted():
    assert decide(T(Risk.READ), Ctx(tainted=True)).action == ALLOW


def test_write_local_allowed_by_default_review_when_ask_always():
    assert decide(T(Risk.WRITE_LOCAL), Ctx()).action == ALLOW
    assert decide(T(Risk.WRITE_LOCAL), Ctx(autonomy="ask_always")).action == REVIEW


def test_external_write_always_review_or_deny_never_allow():
    for tainted, inter, aut in itertools.product([False, True], [True, False],
                                                  ["ask_always", "ask_external", "trusted_routines"]):
        d = decide(T(Risk.WRITE_EXTERNAL), Ctx(tainted=tainted, interactive=inter, autonomy=aut))
        assert d.action == (REVIEW if inter else DENY)


def test_financial_never_autonomous():
    assert decide(T(Risk.FINANCIAL), Ctx()).action == REVIEW
    assert decide(T(Risk.FINANCIAL), Ctx(actor="routine")).action == DENY
    assert decide(T(Risk.FINANCIAL), Ctx(interactive=False)).action == DENY


def test_credential_rules():
    t = T(Risk.CREDENTIAL)
    assert decide(t, Ctx(domain="a.com")).action == REVIEW
    assert decide(t, Ctx(domain="a.com", grants={("a.com", "login")})).action == ALLOW
    assert decide(t, Ctx(domain="a.com", grants={("a.com", "login")}, tainted=True)).action == REVIEW
    assert decide(t, Ctx(actor="scheduler", grants={("a.com", "login")}, domain="a.com")).action == DENY


def test_kill_switch_denies_everything_but_reads():
    assert decide(T(Risk.READ), Ctx(paused=True)).action == ALLOW
    for r in (Risk.WRITE_LOCAL, Risk.WRITE_EXTERNAL, Risk.DESTRUCTIVE, Risk.FINANCIAL, Risk.CREDENTIAL):
        assert decide(T(r), Ctx(paused=True)).action == DENY


def test_first_interact_use_of_domain_needs_grant():
    t = T(Risk.WRITE_LOCAL, ["interact"])
    assert decide(t, Ctx(domain="x.com")).action == REVIEW
    assert decide(t, Ctx(domain="x.com", grants={("x.com", "interact")})).action == ALLOW


def test_network_write_with_taint_reviewed():
    assert decide(T(Risk.WRITE_LOCAL, ["network"]), Ctx(tainted=True)).action == REVIEW


def test_destructive_reviewed():
    assert decide(T(Risk.DESTRUCTIVE), Ctx()).action == REVIEW
    assert decide(T(Risk.DESTRUCTIVE), Ctx(interactive=False)).action == DENY


def test_unisolated_write_with_taint_reviewed():
    t = T(Risk.WRITE_LOCAL, ["unisolated"])
    d_clean = decide(t, Ctx(tainted=False))
    assert d_clean.action == ALLOW
    d_tainted = decide(t, Ctx(tainted=True))
    assert d_tainted.action == REVIEW
    assert "runs code without isolation after reading untrusted content" in d_tainted.reason
    d_non_interactive = decide(t, Ctx(tainted=True, interactive=False))
    assert d_non_interactive.action == DENY
    assert "runs code without isolation after reading untrusted content" in d_non_interactive.reason


def test_injection_seen_policy():
    t_write = T(Risk.WRITE_LOCAL)
    d_clean = decide(t_write, Ctx(injection=False))
    assert d_clean.action == ALLOW
    d_inj = decide(t_write, Ctx(injection=True))
    assert d_inj.action == REVIEW
    assert d_inj.reason == "a fetched page or message looked like a prompt injection"
    d_non_inter = decide(t_write, Ctx(injection=True, interactive=False))
    assert d_non_inter.action == DENY
    assert d_non_inter.reason == "a fetched page or message looked like a prompt injection"

    # READ is still allowed even with injection
    assert decide(T(Risk.READ), Ctx(injection=True)).action == ALLOW

    # Financial rule is stricter and preserved
    d_fin = decide(T(Risk.FINANCIAL), Ctx(injection=True, interactive=False))
    assert d_fin.action == DENY
    assert "financial actions are never autonomous" in d_fin.reason


import datetime

import pytest

from kai.errors import BudgetStop
from kai.store import Store
from kai.usage import Budgets, Ledger


def mk(tmp_path, today="2026-09-25"):
    st = Store(tmp_path / "d.db")
    d = datetime.date.fromisoformat(today)
    return st, Ledger(st, today=lambda: d)


def test_record_and_summary(tmp_path):
    st, lg = mk(tmp_path)
    lg.record("ollama", "qwen", "chat", 10, 20, external=False, ms=50, feature="chat", estimated=True)
    lg.record("claude", "sonnet", "plan", 100, 50, external=True, cost_usd=0.02, ms=900, feature="task")
    s = lg.summary()
    assert s["today"]["external_tokens"] == 150 and s["today"]["local_tokens"] == 30
    assert s["today"]["cost_usd"] == pytest.approx(0.02) and s["today"]["calls"] == 2
    assert s["month"]["external_tokens"] == 150
    by = lg.by_day(days=7)
    assert by[0]["day"] == "2026-09-25" and by[0]["external_tokens"] == 150
    assert {r["feature"] for r in lg.by_feature()} == {"chat", "task"}


def test_mark_since_totals_one_turn(tmp_path):
    st, lg = mk(tmp_path)
    lg.record("claude", "sonnet", "plan", 500, 500, external=True)   # earlier turn, must not count
    m = lg.mark()
    lg.record("ollama", "qwen", "chat", 10, 20)
    lg.record("claude", "sonnet", "plan", 100, 50, external=True)
    assert lg.since(m) == {"ext_tokens": 150, "local_tokens": 30}
    assert lg.since(lg.mark()) == {"ext_tokens": 0, "local_tokens": 0}


def test_day_rollover(tmp_path):
    st, lg = mk(tmp_path, "2026-09-24")
    lg.record("claude", "m", "r", 100, 0, external=True)
    lg2 = Ledger(st, today=lambda: datetime.date(2026, 9, 25))
    assert lg2.summary()["today"]["external_tokens"] == 0
    assert lg2.summary()["month"]["external_tokens"] == 100


def test_budget_levels_and_stop(tmp_path):
    st, lg = mk(tmp_path)
    b = Budgets(st, lg)
    assert b.status()["level"] == "ok"  # no caps set = unlimited
    b.set(daily=1000, monthly=10000)
    lg.record("claude", "m", "r", 700, 0, external=True)
    assert b.status()["level"] == "ok"
    lg.record("claude", "m", "r", 150, 0, external=True)
    st_ = b.status()
    assert st_["level"] == "warn" and st_["daily_pct"] == 85
    b.check()  # warn does not block
    lg.record("claude", "m", "r", 200, 0, external=True)
    assert b.status()["level"] == "stop"
    with pytest.raises(BudgetStop):
        b.check()


def test_local_never_counts_against_caps(tmp_path):
    st, lg = mk(tmp_path)
    b = Budgets(st, lg)
    b.set(daily=10, monthly=10)
    lg.record("ollama", "q", "chat", 5000, 5000, external=False)
    assert b.status()["level"] == "ok"

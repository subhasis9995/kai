"""LIVE acceptance for the Claude Code delegate (PX-30). Opt-in: `pytest -m live tests/test_live_delegate.py -s`.

Spends REAL money on the user's Claude subscription/API (a few cents with the caps below) and needs `claude` on PATH, so it
also needs KAI_LIVE_CLAUDE=1. Runs in a scratch git repo, never in a real project. Prints results for docs/eval/ACCEPTANCE.md."""
import os
import subprocess
import sys

import pytest

from kai.config import load_config
from kai.delegate import Delegate
from kai.store import Store
from kai.usage import Ledger

pytestmark = pytest.mark.live
if os.environ.get("KAI_LIVE_CLAUDE") != "1":
    pytest.skip("set KAI_LIVE_CLAUDE=1 to run against the real claude CLI (costs money)", allow_module_level=True)


@pytest.fixture
def live(tmp_path):
    repo = tmp_path / "scratch"
    repo.mkdir()
    (repo / "a.py").write_text("def add(a, b):\n    return a - b\n")  # a bug to find
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)  # noqa: S603,S607
    st = Store(tmp_path / "d.db")
    st.set_setting("delegate.roots", [str(repo)])
    st.set_setting("delegate.budget_usd", 0.30)
    st.set_setting("delegate.max_budget_usd", 0.50)
    d = Delegate(load_config(), st, ledger=Ledger(st))
    if not d.probe():
        pytest.skip("claude CLI not runnable")
    return d, repo, st


async def test_plan_mode_reads_but_never_writes(live):
    d, repo, _ = live
    job = await d.wait((await d.submit("Find the bug in a.py and explain it. Do not change files.", str(repo), mode="plan"))["id"])
    print(f"\nPX-30 plan: status={job['status']} cost=${job['cost_usd']:.4f} tokens={job['tokens']}")
    assert job["status"] == "done" and "subtract" in (job["result"] or "").lower() or "-" in (job["result"] or "")
    assert (repo / "a.py").read_text().count("a - b") == 1  # untouched


async def test_edit_mode_changes_the_file_and_cost_matches_the_ledger(live):
    d, repo, st = live
    job = await d.wait((await d.submit("Fix the bug in a.py (add must add).", str(repo), mode="edit"))["id"])
    spent = st.conn.execute("select coalesce(sum(cost_usd),0) from usage where feature='delegate'").fetchone()[0]
    print(f"\nPX-30 edit: status={job['status']} cost=${job['cost_usd']:.4f} ledger=${spent:.4f}")
    assert job["status"] == "done" and "a + b" in (repo / "a.py").read_text()
    assert abs(spent - job["cost_usd"]) < 1e-9


async def test_cancel_leaves_no_claude_process(live):
    d, repo, _ = live
    job = await d.submit("Write a very long essay about the history of computing, at least 3000 words.", str(repo), mode="plan")
    import asyncio
    await asyncio.sleep(4)
    await d.cancel(job["id"])
    await asyncio.sleep(1)
    if sys.platform == "win32":
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq claude.exe"], capture_output=True, text=True).stdout  # noqa: S603,S607
    else:
        out = subprocess.run(["pgrep", "-fa", "claude.*--output-format stream-json"], capture_output=True, text=True).stdout  # noqa: S603,S607
    print(f"\nPX-30 cancel: leftover processes:\n{out.strip() or '(none)'}")
    assert "stream-json" not in out and "claude.exe" not in out

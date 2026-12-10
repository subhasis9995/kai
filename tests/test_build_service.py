"""PBD-03 / BD-1..BD-7: the build phase machine with a fake runner and a fake ticket tree (nothing is spent)."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from kai.build.service import BuildService, RunResult
from kai.build.tickets import parse_status
from kai.errors import Conflict, Validation
from kai.store import Store

VERIFY = ["review", "tests", "retro"]
FIX = json.loads(Path("tests/fixtures/bmad_tickets_status.json").read_text(encoding="utf8"))


class Tree:
    """A fake BMAD ticket tree: stories by ref -> status, and what the fake runner may do to it."""
    def __init__(self):
        self.stories: dict[str, dict] = {}
        self.marks: list[tuple] = []
        self.block: dict[str, str] = {}              # ref -> blocked reason the fake build will end with
        self.stall: set[str] = set()                 # refs the fake build leaves untouched
        self.block_seq: dict[str, list[str]] = {}    # ref -> blocked reasons, one per build run, then the build succeeds
        self.diffs: list[str] = []                   # what `git diff --stat` shows after each build run
        self.commits: list[str] = []
        self.branches: list[str] = []
        self.pushed: list[tuple] = []

    def slice(self):
        for i in (1, 2, 3):
            self.stories[f"1.{i}"] = {"status": "ready-for-dev", "reason": ""}

    def data(self):
        t = [{**FIX["tickets"][0], "ref": r, "title": f"Story {r}", "status": s["status"], "blocked_reason": s["reason"], "epic": "epic-x", "after": []}
             for r, s in self.stories.items()]
        ready = [r for r, s in self.stories.items() if s["status"] in ("ready-for-dev", "draft")]
        return {**FIX, "tickets": t, "ready_entries": ready}

    async def board(self, ws):
        return parse_status(self.data())

    async def mark(self, ws, ref, status, blocked=""):
        self.marks.append((ref, status, blocked))
        self.stories[ref] = {"status": status, "reason": blocked}

    async def commit_all(self, ws, message):
        self.commits.append(message)
        return True

    async def ensure_branch(self, ws, name):
        self.branches.append(name)

    async def diff_stat(self, ws):
        return self.diffs.pop(0) if self.diffs else ""

    async def branch(self, ws):
        return self.branches[-1] if self.branches else ""

    async def push(self, ws, remote, branch):
        self.pushed.append((remote, branch))
        return "ok"


class Fake:
    def __init__(self, tree, cost=0.5):
        self.tree, self.calls, self.cost, self.fail_on = tree, [], cost, None
        self.delay = 0.0

    async def __call__(self, prompt, *, phase, cwd, budget_usd, job_id, session_id=""):
        self.calls.append({"phase": phase, "prompt": prompt, "budget": budget_usd})
        if self.delay:
            await asyncio.sleep(self.delay)
        if phase == self.fail_on:
            return RunResult(False, 0.1, error="claude exited 1")
        if phase == "stories":
            self.tree.slice()
        if phase == "build":
            ref = prompt.split("ticket ")[1].split(".\n")[0].split(" ")[0].rstrip(".")
            seq = self.tree.block_seq.get(ref)
            if seq:
                self.tree.stories[ref] = {"status": "blocked", "reason": seq.pop(0)}
            elif ref in self.tree.block:
                self.tree.stories[ref] = {"status": "blocked", "reason": self.tree.block[ref]}
            elif ref not in self.tree.stall:
                self.tree.stories[ref] = {"status": "built", "reason": ""}
        return RunResult(True, self.cost, text=f"{phase} ok")

    def phases(self):
        return [c["phase"] for c in self.calls]


class Boot:
    def __init__(self):
        self.seen = []

    async def __call__(self, ws, *, runner):
        self.seen.append(ws)


@pytest.fixture
def env(tmp_path):
    st = Store(tmp_path / "b.db")
    tree, boot = Tree(), Boot()
    fake = Fake(tree)
    svc = BuildService(st, fake, board=tree.board, mark=tree.mark, bootstrap=boot, vcs=tree)
    return svc, fake, tree, boot, st


async def go(svc, idea="A tiny todo command line tool"):
    jid = await svc.start(idea, "C:/p/todo", session="s1")
    return jid, await svc.wait(jid)


async def test_runs_to_the_prd_gate_and_waits(env):
    svc, fake, tree, boot, st = env
    jid, j = await go(svc)
    assert fake.phases() == ["brief", "prd"] and boot.seen == ["C:/p/todo"]
    assert j["status"] == "awaiting_approval" and j["flags"]["gate"] == "prd" and j["phase"] == "prd"
    assert j["cost"] == pytest.approx(1.0)


async def test_every_gate_in_order_then_epic_acceptance_then_done(env):
    svc, fake, tree, boot, st = env
    jid, j = await go(svc)
    gates = [j["flags"]["gate"]]
    for _ in range(3):
        await svc.approve(jid)
        j = await svc.wait(jid)
        gates.append(j["flags"].get("gate"))
    assert gates == ["prd", "architecture", "stories", "epic"]
    assert fake.phases() == ["brief", "prd", "architecture", "stories", "build", "build", "build", *VERIFY]
    assert all(s["status"] == "built" for s in tree.stories.values())
    await svc.approve(jid)
    j = await svc.wait(jid)
    assert j["status"] == "done" and all(s["status"] == "done" for s in tree.stories.values())
    assert j["flags"]["summary"]["stories"] == 3 and j["step"] == "Delivered"


async def test_stub_plans_are_reset_to_draft_and_committed_before_building(env):
    svc, fake, tree, boot, st = env
    jid, _ = await go(svc)
    await svc.approve(jid)
    await svc.wait(jid)
    await svc.approve(jid)
    await svc.wait(jid)
    assert [m for m in tree.marks if m[1] == "draft"] == [("1.1", "draft", ""), ("1.2", "draft", ""), ("1.3", "draft", "")]
    assert tree.commits == ["BMAD planning artifacts"]
    await svc.approve(jid)
    await svc.wait(jid)
    assert tree.branches == ["epic-x"]


async def test_no_gates_runs_straight_through(env):
    svc, fake, tree, boot, st = env
    svc.set_gates([])
    jid, j = await go(svc)
    assert j["status"] == "done" and fake.phases() == ["brief", "prd", "architecture", "stories", "build", "build", "build", *VERIFY]
    assert all(s["status"] == "built" for s in tree.stories.values())      # no epic gate -> nobody marked them done


async def test_gates_are_validated_and_remembered(env):
    svc, *_ = env
    assert svc.gates() == ("prd", "architecture", "stories", "epic")
    assert svc.set_gates(["stories", "prd"]) == ("prd", "stories")
    with pytest.raises(Validation):
        svc.set_gates(["lunch"])


async def test_request_changes_reruns_only_that_phase_with_the_comment(env):
    svc, fake, tree, boot, st = env
    jid, _ = await go(svc)
    await svc.request_changes(jid, "Add an export-to-CSV command")
    j = await svc.wait(jid)
    assert fake.phases() == ["brief", "prd", "prd"] and "Add an export-to-CSV command" in fake.calls[-1]["prompt"]
    assert "</feedback>" in fake.calls[-1]["prompt"] and "</feedback>" not in fake.calls[0]["prompt"]
    assert j["status"] == "awaiting_approval" and j["flags"]["gate"] == "prd" and st and svc.store.count(jid, "rev:prd") == 1


async def test_request_changes_needs_a_comment_and_a_waiting_job(env):
    svc, fake, tree, boot, st = env
    jid, _ = await go(svc)
    with pytest.raises(Validation):
        await svc.request_changes(jid, "  ")
    await svc.approve(jid)
    await svc.wait(jid)
    await svc.cancel(jid)
    with pytest.raises(Conflict):
        await svc.approve(jid)


async def test_ux_phase_only_for_ui_ideas(env):
    svc, fake, tree, boot, st = env
    svc.set_gates([])
    await go(svc, "A web app dashboard for my invoices")
    assert "ux" in fake.phases()
    fake.calls.clear()
    await go(svc, "A tiny todo command line tool")
    assert "ux" not in fake.phases()


async def test_a_blocked_story_stops_the_job_with_its_reason(env):
    svc, fake, tree, boot, st = env
    tree.block["1.2"] = "plan failed ready-for-development standard"
    svc.set_gates([])
    jid, j = await go(svc)
    assert j["status"] == "blocked" and "1.2" in j["error"] and "ready-for-development" in j["error"]
    assert tree.stories["1.1"]["status"] == "built" and fake.phases().count("build") == 3      # 1.1 once, 1.2 twice (the retry blocked the same way)
    assert svc.store.attempts(jid, "1.2")[-1]["blocked_reason"].startswith("plan failed")


async def test_a_story_that_does_not_progress_stops_the_job(env):
    svc, fake, tree, boot, st = env
    tree.stall.add("1.1")
    svc.set_gates([])
    jid, j = await go(svc)
    assert j["status"] == "blocked" and "did not finish" in j["error"] and "stalled" in j["error"]


async def test_empty_story_breakdown_stops_before_building(env):
    svc, fake, tree, boot, st = env
    tree.slice = lambda: None
    svc.set_gates([])
    jid, j = await go(svc)
    assert j["status"] == "blocked" and "no stories" in j["error"] and "build" not in fake.phases()


async def test_a_failed_run_fails_the_job_and_keeps_the_cost(env):
    svc, fake, tree, boot, st = env
    fake.fail_on = "prd"
    jid, j = await go(svc)
    assert j["status"] == "failed" and "exited 1" in j["error"] and j["cost"] == pytest.approx(0.6)


async def test_the_job_budget_stops_the_next_run(env):
    svc, fake, tree, boot, st = env
    st.set_setting("build.budget_usd", 1.2)
    fake.cost = 0.7
    svc.set_gates([])
    jid, j = await go(svc)
    assert j["status"] == "blocked" and "budget" in j["error"] and fake.phases() == ["brief", "prd"]
    assert fake.calls[1]["budget"] == pytest.approx(0.5)            # the second run only gets what is left


async def test_resume_continues_after_the_finished_phases(env):
    svc, fake, tree, boot, st = env
    svc.set_gates([])
    fake.fail_on = "architecture"
    jid, j = await go(svc)
    assert j["status"] == "failed"
    fake.fail_on = None
    await svc.resume(jid)
    j = await svc.wait(jid)
    assert j["status"] == "done" and fake.phases() == ["brief", "prd", "architecture", "architecture", "stories", "build", "build", "build", *VERIFY]
    assert boot.seen == ["C:/p/todo"]                              # bootstrap is not repeated


async def test_resume_refuses_a_gate_and_a_finished_job(env):
    svc, fake, tree, boot, st = env
    jid, _ = await go(svc)
    with pytest.raises(Conflict):
        await svc.resume(jid)
    await svc.cancel(jid)
    with pytest.raises(Conflict):
        await svc.resume(jid)


async def test_pause_stops_between_runs_and_resume_goes_on(env):
    svc, fake, tree, boot, st = env
    svc.set_gates([])
    fake.delay = 0.05
    jid = await svc.start("A tiny todo command line tool", "C:/p/todo")
    await asyncio.sleep(0.02)
    await svc.pause(jid)
    j = await svc.wait(jid)
    assert j["status"] == "paused" and len(fake.calls) < 8
    fake.delay = 0
    await svc.resume(jid)
    assert (await svc.wait(jid))["status"] == "done"


async def test_cancel_a_running_job(env):
    svc, fake, tree, boot, st = env
    fake.delay = 5
    jid = await svc.start("A tiny todo command line tool", "C:/p/todo")
    await asyncio.sleep(0.02)
    j = await svc.cancel(jid)
    assert j["status"] == "cancelled" and not svc._alive(jid)


async def test_restart_marks_active_jobs_interrupted(env):
    svc, fake, tree, boot, st = env
    jid = svc.store.create_job("x idea here", workspace="w")
    svc.store.move(jid, "running")
    again = BuildService(st, fake, board=tree.board, mark=tree.mark, bootstrap=boot, vcs=tree)
    assert again.get(jid)["status"] == "interrupted"


async def test_start_validates_input(env):
    svc, *_ = env
    with pytest.raises(Validation):
        await svc.start("x", "C:/p")
    with pytest.raises(Validation):
        await svc.start("A tiny todo command line tool", "")


async def test_finish_hook_hears_about_gates_and_the_end(env):
    svc, fake, tree, boot, st = env
    heard = []
    svc.on_finish = lambda row: heard.append(row["status"])
    jid, _ = await go(svc)
    await svc.cancel(jid)
    assert heard == ["awaiting_approval"]


# ---- PBD-04: loop limits (BD-L1..L5) -------------------------------------------------------------------------------------
async def test_a_blocked_story_is_retried_with_the_reason_and_can_then_succeed(env):
    svc, fake, tree, boot, st = env
    tree.block_seq["1.2"] = ["plan failed ready-for-development standard"]
    svc.set_gates([])
    jid, j = await go(svc)
    assert j["status"] == "done" and tree.stories["1.2"]["status"] == "built"
    builds = [c for c in fake.calls if c["phase"] == "build"]
    assert len(builds) == 4 and "ticket 1.2" in builds[1]["prompt"] and "ticket 1.2" in builds[2]["prompt"]
    assert "plan failed ready-for-development standard" in builds[2]["prompt"] and "</feedback>" not in builds[1]["prompt"]
    assert ("1.2", "draft", "") in tree.marks[3:]                                  # reopened for the retry
    assert svc.store.count(jid, "story:1.2") == 2


async def test_three_different_failures_use_up_the_attempts(env):
    svc, fake, tree, boot, st = env
    tree.block_seq["1.1"] = ["reason a", "reason b", "reason c", "reason d"]
    tree.diffs = ["1 file changed", "2 files changed", "3 files changed"]
    svc.set_gates([])
    jid, j = await go(svc)
    assert j["status"] == "blocked" and "3 attempts" in j["error"] and "reason c" in j["error"]
    assert fake.phases().count("build") == 3 and svc.store.count(jid, "story:1.1") == 3


async def test_the_same_blocked_reason_twice_is_a_stall(env):
    svc, fake, tree, boot, st = env
    tree.block_seq["1.1"] = ["same reason", "same reason", "same reason"]
    tree.diffs = ["a", "b"]
    svc.set_gates([])
    jid, j = await go(svc)
    assert j["status"] == "blocked" and "stalled" in j["error"] and "same reason" in j["error"]
    assert fake.phases().count("build") == 2


async def test_an_identical_diff_twice_is_a_stall_even_with_different_reasons(env):
    svc, fake, tree, boot, st = env
    tree.block_seq["1.1"] = ["reason a", "reason b", "reason c"]
    tree.diffs = ["same diff", "same diff"]
    svc.set_gates([])
    jid, j = await go(svc)
    assert j["status"] == "blocked" and "stalled" in j["error"] and fake.phases().count("build") == 2


async def test_attempts_keep_the_diff_for_the_record(env):
    svc, fake, tree, boot, st = env
    tree.block_seq["1.1"] = ["reason a"]
    tree.diffs = ["1 file changed"]
    svc.set_gates([])
    jid, _ = await go(svc)
    assert svc.store.attempts(jid, "1.1")[0]["diff"] == "1 file changed"


async def test_only_three_revisions_per_phase_then_the_gate_holds(env):
    svc, fake, tree, boot, st = env
    jid, _ = await go(svc)
    for i in range(3):
        await svc.request_changes(jid, f"change {i}")
        await svc.wait(jid)
    with pytest.raises(Conflict, match="3 revisions"):
        await svc.request_changes(jid, "one more")
    j = svc.get(jid)
    assert j["status"] == "awaiting_approval" and fake.phases().count("prd") == 4
    await svc.approve(jid)                                                           # approving as is still works
    assert (await svc.wait(jid))["flags"]["gate"] == "architecture"


async def test_the_wall_clock_stops_the_job(env):
    svc, fake, tree, boot, st = env
    st.set_setting("build.wall_minutes", 0.001)
    fake.delay = 0.1
    svc.set_gates([])
    jid, j = await go(svc)
    assert j["status"] == "blocked" and "time limit" in j["error"] and fake.phases() == ["brief"]
    assert j["flags"]["active_s"] > 0.05


async def test_resume_after_a_story_stop_gives_that_story_fresh_attempts(env):
    svc, fake, tree, boot, st = env
    tree.block_seq["1.2"] = ["a", "b", "c"]
    tree.diffs = ["1", "2", "3"]
    svc.set_gates([])
    jid, j = await go(svc)
    assert j["status"] == "blocked" and j["flags"]["stopped_story"] == "1.2"
    await svc.resume(jid)
    j = await svc.wait(jid)
    assert j["status"] == "done" and tree.stories["1.2"]["status"] == "built" and svc.get(jid)["flags"]["stopped_story"] == ""
    assert svc.store.count(jid, "story:1.2") == 1


async def to_epic_gate(svc):
    jid, _ = await go(svc)
    for _ in range(3):
        await svc.approve(jid)
        j = await svc.wait(jid)
    assert j["flags"]["gate"] == "epic"
    return jid


async def test_verify_runs_review_tests_and_retro_then_waits_at_the_epic_gate(env):
    svc, fake, tree, boot, st = env
    jid = await to_epic_gate(svc)
    j = svc.get(jid)
    assert j["status"] == "awaiting_approval" and j["phase"] == "verify" and "verify" in j["flags"]["done"]
    assert fake.phases()[-3:] == VERIFY
    prompts = {c["phase"]: c["prompt"] for c in fake.calls}
    assert "bmad-code-review" in prompts["review"] and "bmad-qa-generate-e2e-tests" in prompts["tests"] and "bmad-retrospective" in prompts["retro"]
    assert "Verify" not in tree.commits and any("verification" in m.lower() for m in tree.commits)


async def test_epic_changes_fix_then_verify_again_and_are_capped(env):
    svc, fake, tree, boot, st = env
    fake.cost = 0.1
    jid = await to_epic_gate(svc)
    await svc.request_changes(jid, "the delete command crashes on an empty list")
    j = await svc.wait(jid)
    assert j["status"] == "awaiting_approval" and j["flags"]["gate"] == "epic"
    tail = fake.phases()[-4:]
    assert tail == ["fix", *VERIFY]
    fix = [c for c in fake.calls if c["phase"] == "fix"][0]["prompt"]
    assert "delete command crashes" in fix and "</feedback>" in fix
    for _ in range(2):
        await svc.request_changes(jid, "again")
        await svc.wait(jid)
    with pytest.raises(Conflict, match="revisions"):
        await svc.request_changes(jid, "once more")


async def test_a_failed_verify_run_stops_the_job_and_resume_skips_finished_phases(env):
    svc, fake, tree, boot, st = env
    fake.fail_on = "tests"
    jid, _ = await go(svc)
    for _ in range(3):
        await svc.approve(jid)
        j = await svc.wait(jid)
    assert j["status"] == "failed" and j["phase"] == "verify" and "claude exited" in j["error"]
    fake.fail_on = None
    n = len(fake.calls)
    await svc.resume(jid)
    j = await svc.wait(jid)
    assert j["status"] == "awaiting_approval" and j["flags"]["gate"] == "epic"
    assert "build" not in fake.phases()[n:]

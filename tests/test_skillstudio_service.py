"""PSK-18: the whole Skill Studio flow with a scripted Claude and a scripted agent loop (no network, no real tools)."""
import asyncio
import json

import pytest

from kai.errors import ProviderDown
from kai.onebrain.brain import Brain
from kai.onebrain.catalog import Capability, Catalog, skill_cards
from kai.skills import SkillLibrary
from kai.skillstudio import verify
from kai.skillstudio.service import SkillStudio
from kai.store import Store

DESC = "summarise my daily standup notes into done next and blockers"


def reply(**over):
    d = {"name": "standup-summary", "description": DESC, "when_to_use": "daily standup", "examples": ["summarise my standup notes", "standup notes into done next blockers"],
         "triggers": [], "negative_phrases": ["what is a standup"], "tools": ["mail_search"],
         "body": "1. Read the notes.\n2. Write done, next and blockers.\n3. If unsure, ask the user.",
         "tests": {"positive": ["summarise my standup notes", "standup notes into done next blockers", "give me my standup summary done next blockers"],
                   "negative": ["what is a standup", "water the plants", "analyse Reliance stock"], "sample_input": "summarise my standup notes"},
         "acceptance": ["calls:mail_search", "output_has:done"], "python": None}
    d.update(over)
    return d


class Claude:
    def __init__(self, author=None, review=None, judge=None):
        self.author, self.review = list(author or [reply()]), list(review or [{"verdict": "pass"}])
        self.calls = []

    async def __call__(self, kind, prompt, **kw):
        self.calls.append((kind, prompt, kw))
        n = sum(1 for c in self.calls if c[0] == kind)
        q = self.author if kind == "skill_author" else self.review
        r = q[min(n - 1, len(q) - 1)]
        if isinstance(r, Exception):
            raise r
        return r if isinstance(r, str) else json.dumps(r)

    def count(self, kind):
        return sum(1 for c in self.calls if c[0] == kind)


async def good_run(goal, playbook, tools, max_risk):
    return "Here are done, next and blockers", [{"tool": "mail_search", "args": {}, "status": "ok", "dry": False}], "done"


@pytest.fixture
def env(tmp_path):
    lib = SkillLibrary(tmp_path)
    st = Store(tmp_path / "k.db")
    base = [Capability("mail_search", description="search mail", risk="READ"), Capability("mail_send", description="send mail", risk="WRITE_EXTERNAL"),
            Capability("analyse_stock", description="full stock analysis of a company share", examples=("analyse Reliance stock",))]
    cat = lambda: Catalog([*base, *skill_cards(lib.skills_dir)])  # noqa: E731
    brain = Brain(llm=None, catalog_fn=cat)
    lib.subscribe(brain.refresh_now)
    claude = Claude()
    audit = type("A", (), {"rows": [], "record": lambda self, *a, **k: self.rows.append((a, k))})()
    studio = SkillStudio(lib, claude, cat, good_run, st, audit=audit)
    return studio, lib, st, claude, brain, audit


async def test_create_writes_a_verified_draft_that_is_not_live_yet(env):
    studio, lib, st, claude, brain, audit = env
    out = await studio.create("make me a skill that summarises my standup notes into done next and blockers")
    assert out.kind == "drafted" and out.passed, out.issues
    assert out.name == "standup-summary" and out.report["passed"] and out.trial.ok
    assert lib._meta("standup-summary")["status"] == "draft" and lib._meta("standup-summary")["source"] == "studio"
    assert verify.check(lib, "standup-summary") == (True, "")
    assert brain.catalog().get("skill:standup-summary").healthy is False          # not callable until approved
    assert [r["ref"] for r in st.conn.execute("select * from approval where status='pending'")] == ["standup-summary"]
    assert claude.count("skill_author") == 1 and claude.count("skill_review") == 1
    assert any(a[0][1] == "skill.create" for a in audit.rows)


async def test_approve_makes_it_callable_on_the_very_next_catalog_read_with_no_restart(env):
    studio, lib, st, claude, brain, audit = env
    await studio.create("make a skill that summarises my standup notes into done next and blockers")
    out = await studio.approve("standup-summary")
    assert out.kind == "approved" and "live" in out.message
    cap = brain.catalog().get("skill:standup-summary")
    assert cap.healthy is True and "done, next and blockers" in cap.body
    assert st.conn.execute("select status from approval").fetchone()[0] == "approved"
    assert lib.load_skill("standup-summary")


async def test_an_existing_skill_short_circuits_before_any_model_call(env):
    studio, lib, st, claude, *_ = env
    lib.add_skill("standup", f"---\ndescription: {DESC}\nexamples: summarise my standup | standup summary\n---\n1. read\n")
    out = await studio.create("make a skill that summarises my daily standup notes into done next and blockers")
    assert out.kind == "need" and out.need.verdict == "exists_skill" and claude.calls == []


async def test_force_skips_the_need_check(env):
    studio, lib, st, claude, *_ = env
    lib.add_skill("standup", f"---\ndescription: {DESC}\nexamples: summarise my standup | standup summary\n---\n1. read\n")
    out = await studio.create("make a skill that summarises my daily standup notes into done next and blockers", force=True)
    assert out.kind == "drafted"


async def test_claude_down_refuses_and_writes_nothing(env):
    studio, lib, st, claude, *_ = env
    claude.author = [ProviderDown("Claude is down")]
    out = await studio.create("make a skill that summarises my standup notes into done next and blockers")
    assert out.kind == "refused" and "Claude" in out.message
    assert lib.all_skills() == [] and st.conn.execute("select count(*) from approval").fetchone()[0] == 0


async def test_unresolved_draft_is_saved_for_editing_but_cannot_be_approved(env):
    studio, lib, st, claude, *_ = env
    claude.review = [{"verdict": "fail", "unmet_requirements": ["does not list blockers"]}]
    out = await studio.create("make a skill that summarises my standup notes into done next and blockers")
    assert out.kind == "drafted" and not out.passed and "does not list blockers" in out.issues
    assert out.trial.status == "skipped"                                           # a trial is not paid for when earlier checks failed
    assert st.conn.execute("select count(*) from approval").fetchone()[0] == 0
    res = await studio.approve("standup-summary")
    assert res.kind == "error" and lib._meta("standup-summary")["status"] == "draft"


async def test_a_failed_trial_blocks_approval(env):
    studio, lib, st, claude, *_ = env
    async def bad(goal, playbook, tools, max_risk):
        return "no", [], "done"
    studio.runner = bad
    out = await studio.create("make a skill that summarises my standup notes into done next and blockers")
    assert not out.passed and "calls:mail_search" in out.issues


async def test_routing_failure_gets_one_fix_round(env):
    studio, lib, st, claude, *_ = env
    bad_tests = {"positive": ["completely unrelated words", "more unrelated words", "still unrelated"], "negative": ["what is a standup", "water the plants",
                 "analyse Reliance stock"], "sample_input": "summarise my standup notes"}
    claude.author = [reply(tests=bad_tests), reply()]
    out = await studio.create("make a skill that summarises my standup notes into done next and blockers")
    assert out.passed and claude.count("skill_author") == 2
    fix = next(c[1] for c in claude.calls if c[0] == "skill_author" and "Mode: revise" in c[1])
    assert "[routing]" in fix and "should pick this skill" in fix                       # the routing failure was handed back to Claude


async def test_invalid_name_is_never_written(env):
    studio, lib, *_ = env
    studio.ask.author = [reply(name="!!")]
    out = await studio.create("make a skill that summarises my standup notes into done next and blockers")
    assert out.kind == "invalid" and lib.all_skills() == []


async def test_revise_stages_beside_the_live_version_and_approval_promotes_it(env):
    studio, lib, st, claude, brain, _ = env
    await studio.create("make a skill that summarises my standup notes into done next and blockers")
    await studio.approve("standup-summary")
    live_before = lib.read_skill("standup-summary")
    claude.author = [reply(body="1. Read the notes.\n2. Write done, next and blockers.\n3. Also list attachments.\n4. If unsure, ask the user.")]
    out = await studio.revise("standup-summary", "also list attachments")
    assert out.kind == "staged" and out.passed and "attachments" in out.diff
    assert lib.read_skill("standup-summary") == live_before                          # the live version keeps serving
    assert "attachments" not in brain.catalog().get("skill:standup-summary").body       # not live until approved
    res = await studio.approve("standup-summary")
    assert res.kind == "approved" and "attachments" in lib.read_skill("standup-summary") and lib._meta("standup-summary")["version"] == 2
    assert (lib.skills_dir / "standup-summary" / "history" / "v1.md").exists() and lib.pending_text("standup-summary") is None


async def test_a_failed_revision_never_touches_the_live_version(env):
    studio, lib, st, claude, *_ = env
    await studio.create("make a skill that summarises my standup notes into done next and blockers")
    await studio.approve("standup-summary")
    live = lib.read_skill("standup-summary")
    claude.review = [{"verdict": "fail", "unmet_requirements": ["x"]}]
    out = await studio.revise("standup-summary", "do something odd")
    assert out.kind == "staged" and not out.passed and lib.read_skill("standup-summary") == live
    assert (await studio.approve("standup-summary")).kind == "error"
    assert lib.read_skill("standup-summary") == live


async def test_discard_a_draft_moves_it_to_the_trash(env):
    studio, lib, st, claude, *_ = env
    await studio.create("make a skill that summarises my standup notes into done next and blockers")
    assert (await studio.discard("standup-summary")).kind == "discarded" and lib.all_skills() == []
    assert [t["name"] for t in lib.list_trash()] == ["standup-summary"]
    assert st.conn.execute("select count(*) from approval where status='pending'").fetchone()[0] == 0


async def test_discard_a_staged_change_keeps_the_live_skill(env):
    studio, lib, st, claude, *_ = env
    await studio.create("make a skill that summarises my standup notes into done next and blockers")
    await studio.approve("standup-summary")
    live = lib.read_skill("standup-summary")
    await studio.revise("standup-summary", "tweak")
    assert (await studio.discard("standup-summary")).kind == "discarded"
    assert lib.pending_text("standup-summary") is None and lib.read_skill("standup-summary") == live
    assert (await studio.discard("standup-summary")).kind == "error"     # a live skill is not "discarded": it is deleted


async def test_delete_goes_to_the_trash_and_restore_brings_it_back(env):
    studio, lib, st, claude, brain, _ = env
    await studio.create("make a skill that summarises my standup notes into done next and blockers")
    await studio.approve("standup-summary")
    assert (await studio.delete("standup-summary")).kind == "deleted"
    assert brain.catalog().get("skill:standup-summary") is None
    assert (await studio.restore("standup-summary")).kind == "restored"
    assert brain.catalog().get("skill:standup-summary").healthy is True
    assert (await studio.restore("nope")).kind == "error"


async def test_deleting_a_built_in_asks_first(env):
    studio, lib, *_ = env
    lib.add_skill("python-tdd", "---\ndescription: tdd\n---\n1. test\n", source="hand")
    out = await studio.delete("python-tdd")
    assert out.kind == "confirm" and lib.all_skills()
    assert (await studio.delete("python-tdd", builtin_ok=True)).kind == "deleted"


async def test_try_run_uses_the_users_input_and_changes_nothing(env):
    studio, lib, st, claude, *_ = env
    await studio.create("make a skill that summarises my standup notes into done next and blockers")
    seen = []
    async def run(goal, playbook, tools, max_risk):
        seen.append(goal)
        return "done next blockers", [{"tool": "mail_search", "args": {}, "status": "ok", "dry": False}], "done"
    studio.runner = run
    before = lib.read_skill("standup-summary")
    out = await studio.try_run("standup-summary", "summarise Monday's notes")
    assert out.kind == "tried" and seen == ["summarise Monday's notes"] and lib.read_skill("standup-summary") == before


async def test_every_run_is_a_work_board_job_with_a_step_and_can_be_cancelled(env):
    studio, lib, st, claude, *_ = env
    gate = asyncio.Event()
    async def slow(goal, playbook, tools, max_risk):
        gate.set()
        await asyncio.sleep(30)
    studio.runner = slow
    t = asyncio.create_task(studio.create("make a skill that summarises my standup notes into done next and blockers"))
    await gate.wait()
    (jid, job), = studio.jobs.items()
    assert job["status"] == "running" and "trial" in job["step"] and studio.cancel(jid)
    with pytest.raises(asyncio.CancelledError):
        await t
    assert studio.jobs[jid]["status"] == "failed" and studio.jobs[jid]["error"] == "cancelled"


async def test_work_board_rows_show_step_and_cancel(env):
    from kai.work import skill_rows
    studio, lib, st, claude, *_ = env
    await studio.create("make a skill that summarises my standup notes into done next and blockers")
    rows = skill_rows(studio)
    assert len(rows) == 1 and rows[0]["source"] == "skill" and rows[0]["status"] == "done" and rows[0]["cancel"] is False
    assert rows[0]["title"].startswith("Skill: make a skill")

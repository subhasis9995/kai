"""PBD-03 / BD-3: workspace bootstrap and the PBD-00 spike workarounds (fake commands, real files)."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from kai.build import bootstrap as bs
from kai.build.service import RunResult
from kai.build.tickets import BoardError, parse_status


def put(root, rel, text="# x"):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf8")


def test_fix_scripts_copies_tickets_and_frontmatter_without_overwriting(tmp_path):
    put(tmp_path, ".claude/skills/bmod-method/scripts/tickets.py", "tickets")
    put(tmp_path, ".claude/skills/bmad-agent-po/scripts/frontmatter.py", "fm")
    put(tmp_path, ".claude/skills/bmad-agent-po/scripts/memlog.py", "memlog")
    (tmp_path / "_bmad/scripts").mkdir(parents=True)
    put(tmp_path, "_bmad/method/scripts/memlog.py", "mine")
    copied = bs.fix_scripts(tmp_path)
    assert (tmp_path / "_bmad/method/scripts/tickets.py").read_text() == "tickets"
    assert (tmp_path / "_bmad/scripts/frontmatter.py").read_text() == "fm"
    assert (tmp_path / "_bmad/method/scripts/memlog.py").read_text() == "mine"          # never overwritten
    assert "_bmad/method/scripts/memlog.py" not in [c.replace("\\", "/") for c in copied]
    assert bs.fix_scripts(tmp_path) == []                                              # idempotent


def cmds():
    seen = []

    async def run(args, **kw):
        seen.append(args)
        return SimpleNamespace(returncode=0, stdout="", stderr="", ok=True)
    return seen, run


async def test_bootstrap_runs_each_missing_step_once(tmp_path, monkeypatch):
    seen, run = cmds()
    calls = []

    async def runner(prompt, *, phase, cwd):
        calls.append((phase, "bmad setup" in prompt))
        put(tmp_path, "_bmad/config.toml")
        put(tmp_path, ".claude/skills/bmod-method/scripts/tickets.py")
        return RunResult(True)
    await bs.bootstrap_workspace(tmp_path, runner=runner, run=run, probe=False)
    assert [a[1] if len(a) > 1 else a[0] for a in seen][:1] == ["init"]
    assert any("bmad-method" in a for a in seen) and calls == [("setup", True)]
    assert (tmp_path / "_bmad/method/scripts/tickets.py").exists()


async def test_bootstrap_skips_what_already_exists(tmp_path):
    (tmp_path / ".git").mkdir()
    put(tmp_path, ".claude/skills/bmad/SKILL.md")
    put(tmp_path, "_bmad/config.toml")
    put(tmp_path, "_bmad/method/scripts/tickets.py")
    seen, run = cmds()

    async def runner(*a, **k):
        raise AssertionError("setup must not run again")
    await bs.bootstrap_workspace(tmp_path, runner=runner, run=run, probe=False)
    assert seen == []


async def test_bootstrap_reports_a_failed_setup_and_missing_scripts(tmp_path):
    (tmp_path / ".git").mkdir()
    put(tmp_path, ".claude/skills/bmad/SKILL.md")
    _, run = cmds()

    async def bad(*a, **k):
        return RunResult(False, error="permission denied")
    with pytest.raises(Exception, match="setup failed"):
        await bs.bootstrap_workspace(tmp_path, runner=bad, run=run, probe=False)

    async def empty(*a, **k):
        put(tmp_path, "_bmad/config.toml")
        return RunResult(True)
    with pytest.raises(BoardError, match="did not produce"):
        await bs.bootstrap_workspace(tmp_path, runner=empty, run=run, probe=False)


async def test_commit_and_branch_commands(tmp_path):
    seen = []

    async def run(args, **kw):
        seen.append(args[1:])
        rc = 1 if args[1:3] == ["checkout", "epic-a"] else 0
        return SimpleNamespace(returncode=rc, stdout="master\n", stderr="", ok=rc == 0)
    assert await bs.commit_all(tmp_path, "msg", run=run) is True
    assert seen == [["add", "-A"], ["commit", "-m", "msg"]]
    seen.clear()
    await bs.ensure_branch(tmp_path, "epic-a", run=run)
    assert seen[-1] == ["checkout", "-b", "epic-a"]
    seen.clear()
    await bs.ensure_branch(tmp_path, "master", run=run)                  # already there
    assert seen == [["rev-parse", "--abbrev-ref", "HEAD"]]


def test_parse_status_still_accepts_what_the_fake_tree_builds():
    assert parse_status({"tickets": []})["total"] == 0


async def test_diff_signature_is_head_plus_diff_stat(tmp_path):
    async def run(args, **kw):
        out = {"rev-parse": "abc123\n", "diff": " a.py | 2 +-\n"}[args[1]]
        return SimpleNamespace(returncode=0, stdout=out, stderr="", ok=True)
    assert await bs.diff_signature(tmp_path, run=run) == "abc123\na.py | 2 +-"


def test_retry_prompt_carries_the_reason_as_data():
    from kai.build import prompts
    p = prompts.render("build", ref="1.2", retry="plan failed")
    assert "ticket 1.2" in p and "<previous_attempt>plan failed</previous_attempt>" in p
    assert "previous_attempt" not in prompts.render("build", ref="1.2")


async def test_probe_accepts_no_active_initiative_but_not_other_board_errors(tmp_path, monkeypatch):
    """Found live (PBD-30 rerun for PTM-61): newer BMAD answers `no active initiative` before a job has one; the script ran, so setup is fine."""
    put(tmp_path, ".git/HEAD")
    put(tmp_path, ".claude/skills/bmad/SKILL.md")
    put(tmp_path, "_bmad/config.toml")
    put(tmp_path, "_bmad/method/scripts/tickets.py")

    async def never(*a, **k):
        raise AssertionError("no runner needed")
    for msg, ok in (('{"error": "no active initiative: set core.active_initiative"}', True), ("tickets.py crashed", False)):
        async def board(ws, _m=msg, **k):
            raise bs.BoardError(_m)
        monkeypatch.setattr(bs, "read_board", board)
        if ok:
            await bs.bootstrap_workspace(tmp_path, runner=never, run=never)
        else:
            with pytest.raises(bs.BoardError):
                await bs.bootstrap_workspace(tmp_path, runner=never, run=never)

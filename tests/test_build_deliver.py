"""PBD-21 / BD-7: the deliver phase writes a hand-over and never pushes without an explicit, confirmed request."""
from __future__ import annotations

import json

import pytest
from tests.test_build_service import VERIFY, env, go  # noqa: F401

from kai.build.deliver import DELIVERY, REMOTE_OK, run_hints
from kai.errors import Conflict, Validation


def test_run_hints_read_the_project_files(tmp_path):
    assert run_hints(tmp_path) == []
    (tmp_path / "package.json").write_text(json.dumps({"scripts": {"dev": "vite", "test": "vitest", "lint": "x"}}), encoding="utf8")
    assert run_hints(tmp_path) == ["npm install", "npm run dev", "npm test"]
    (tmp_path / "pyproject.toml").write_text("[project]", encoding="utf8")
    assert run_hints(tmp_path)[-2:] == ["uv sync", "uv run pytest"]
    (tmp_path / "package.json").write_text("{not json", encoding="utf8")
    assert run_hints(tmp_path)[0] == "npm install"


def test_remote_names_cannot_be_options():
    assert REMOTE_OK.match("origin") and REMOTE_OK.match("https://github.com/me/app.git") and REMOTE_OK.match("git@github.com:me/app.git")
    assert not REMOTE_OK.match("--force") and not REMOTE_OK.match("a b") and not REMOTE_OK.match("")


async def finish(svc, tmp_path):
    svc.set_gates([])
    jid = await svc.start("A tiny todo command line tool", str(tmp_path), session="s1")
    return jid, await svc.wait(jid)


async def test_deliver_writes_the_handover_commits_it_and_pushes_nothing(env, tmp_path):  # noqa: F811
    svc, fake, tree, boot, st = env
    (tmp_path / "package.json").write_text(json.dumps({"scripts": {"start": "node ."}}), encoding="utf8")
    jid, j = await finish(svc, tmp_path)
    assert j["status"] == "done"
    doc = (tmp_path / DELIVERY).read_text(encoding="utf8")
    assert "Delivery: " in doc and "npm run start" in doc and "epic-x" in doc and "Nothing was pushed" in doc and "Story 1.1" in doc
    s = j["flags"]["summary"]
    assert s["branch"] == "epic-x" and s["doc"] == DELIVERY and s["run"] == ["npm install", "npm run start"] and s["stories"] == 3
    assert any("hand-over" in m.lower() for m in tree.commits) and tree.pushed == []
    assert fake.phases()[-3:] == VERIFY                                     # deliver itself spends nothing


async def test_push_needs_a_finished_job_a_safe_remote_and_confirmation(env, tmp_path):  # noqa: F811
    svc, fake, tree, boot, st = env
    jid, j = await finish(svc, tmp_path)
    with pytest.raises(Validation, match="confirm"):
        await svc.push(jid, "origin", confirm=False)
    with pytest.raises(Validation, match="remote"):
        await svc.push(jid, "--force", confirm=True)
    assert tree.pushed == []
    out = await svc.push(jid, "origin", confirm=True)
    assert tree.pushed == [("origin", "epic-x")] and out["flags"]["pushed"] == {"remote": "origin", "branch": "epic-x"}


async def test_push_refuses_an_unfinished_job(env, tmp_path):  # noqa: F811
    svc, fake, tree, boot, st = env
    jid, j = await go(svc)                                                  # waiting at the PRD gate
    with pytest.raises(Conflict):
        await svc.push(jid, "origin", confirm=True)
    assert tree.pushed == []

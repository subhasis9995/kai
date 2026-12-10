import sys

from kai import paths, prompts, spa
from kai.config import load_config


def test_source_checkout_paths():
    assert (paths.prompts_dir() / "assess.md").exists()
    assert prompts.DIR == paths.prompts_dir()


def test_frozen_bundle_uses_meipass(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert paths.frozen() and paths.resource_root() == tmp_path


def test_app_home_env_and_default(monkeypatch, tmp_path):
    monkeypatch.setenv("KAI_HOME", str(tmp_path / "h"))
    assert paths.app_home() == tmp_path / "h"
    assert load_config(env_file=tmp_path / "nope.env").home == tmp_path / "h"
    monkeypatch.delenv("KAI_HOME")
    assert paths.app_home() == paths.resource_root()


def test_env_file_lives_in_the_app_home_when_set(monkeypatch, tmp_path):
    home = tmp_path / "h"
    home.mkdir()
    (home / ".env").write_text("LOCAL_MODEL=my-model\n", encoding="utf-8")
    monkeypatch.setenv("KAI_HOME", str(home))
    monkeypatch.delenv("LOCAL_MODEL", raising=False)
    assert load_config().local_model == "my-model"


def test_seed_home_copies_default_skills_once_and_never_overwrites(monkeypatch, tmp_path):
    res = tmp_path / "res"
    (res / "skills" / "greet").mkdir(parents=True)
    (res / "skills" / "greet" / "SKILL.md").write_text("default", encoding="utf-8")
    monkeypatch.setattr(paths, "resource_root", lambda: res)
    home = tmp_path / "home"
    assert paths.seed_home(home) == ["greet"]
    assert all((home / d).is_dir() for d in ("data", "lessons", "models", "skills"))
    (home / "skills" / "greet" / "SKILL.md").write_text("edited by user", encoding="utf-8")
    assert paths.seed_home(home) == []
    assert (home / "skills" / "greet" / "SKILL.md").read_text(encoding="utf-8") == "edited by user"


def test_spa_dist_resolution(monkeypatch, tmp_path):
    monkeypatch.setenv("KAI_UI_DIST", str(tmp_path / "d"))
    assert spa.default_dist() == tmp_path / "d"
    monkeypatch.delenv("KAI_UI_DIST")
    assert spa.default_dist() == paths.ui_dist_dir()


def test_seed_home_also_copies_shipped_agents_and_team_playbooks_with_their_licence_notice(monkeypatch, tmp_path):
    res = tmp_path / "res"
    (res / "agents" / "critic").mkdir(parents=True)
    (res / "agents" / "critic" / "AGENT.md").write_text("role", encoding="utf-8")
    (res / "agents" / "SOURCE-build-roles.md").write_text("notice", encoding="utf-8")
    (res / "teams" / "review").mkdir(parents=True)
    (res / "teams" / "review" / "TEAM.md").write_text("team", encoding="utf-8")
    monkeypatch.setattr(paths, "resource_root", lambda: res)
    home = tmp_path / "home"
    made = paths.seed_home(home)
    assert set(made) == {"agents/critic", "agents/SOURCE-build-roles.md", "teams/review"}
    assert (home / "agents" / "SOURCE-build-roles.md").read_text(encoding="utf-8") == "notice" and (home / "teams" / "review" / "TEAM.md").is_file()
    (home / "agents" / "critic" / "AGENT.md").write_text("edited by user", encoding="utf-8")
    assert paths.seed_home(home) == [] and (home / "agents" / "critic" / "AGENT.md").read_text(encoding="utf-8") == "edited by user"

"""PSU-01..: the setup helper's pure parts. Fake `which`, fake runner, tmp repo: nothing is installed or downloaded."""
import json
import sqlite3

import pytest

from kai import setup as su
from kai.config import Config


class Fake:
    """Records commands; `have` is the set of tools on PATH; `fail` names commands that return 1."""

    def __init__(self, have=(), fail=(), listing="NAME ID SIZE MODIFIED", online=True):
        self.have, self.fail, self.listing, self.cmds, self.online = set(have), set(fail), listing, [], online

    def which(self, name):
        return f"/bin/{name}" if name in self.have else None

    def run(self, cmd, cwd=None, quiet=False, timeout=None):
        self.cmds.append(cmd)
        if cmd[:2] == ["ollama", "list"]:
            return 0, self.listing
        if cmd[0] in self.fail:
            return 1, "boom"
        if cmd[0] == "npm" and cmd[1] == "view":
            return 0, "7.1.0"
        if cmd[0] == "npx":
            return 0, "10.0"
        return 0, ""


def make(tmp_path, fake=None, answers=(), platform="win32", **kw):
    fake = fake or Fake()
    (tmp_path / ".env.example").write_text("GOOGLE_API_KEY=\nLOCAL_MODEL=qwen3:4b-instruct\nKAI_HOME=C:\\x\nTELEGRAM_BOT_TOKEN=\n", encoding="utf-8")
    it, lines = iter(answers), []
    env = su.Env(root=tmp_path, platform=platform, which=fake.which, run=fake.run, net_ok=lambda: fake.online, prompt=lambda q: next(it, ""),
                 secret=lambda q: "", out=lines.append, home=tmp_path / "home", **kw)
    env.lines = lines
    return env, fake


def by_id(steps):
    return {s.id: s for s in steps}


def test_default_models_match_config():
    assert su.DEFAULT_LOCAL_MODEL == Config.local_model and su.DEFAULT_EMBED_MODEL == Config.embed_model


def test_detect_nothing_installed(tmp_path):
    env, _ = make(tmp_path)
    steps = su.build_steps(env)
    present = su.detect(steps, env)
    for sid in ("git", "uv", "node", "pnpm", "claude", "deps", "ui-install", "ui-build", "env", "roots", "models"):
        assert not present[sid], sid
    assert not present["gemini"]


def test_detect_with_tools_and_files(tmp_path):
    env, _ = make(tmp_path, Fake(have={"git", "uv", "node", "npx", "pnpm", "claude", "gemini", "ollama"}, listing=(
        "NAME ID SIZE\nqwen3:4b-instruct abc 2GB x\nnomic-embed-text:latest abc 1GB x")))
    (tmp_path / "src" / "ui" / "node_modules").mkdir(parents=True)
    (tmp_path / "src" / "ui" / "dist").mkdir()
    (tmp_path / "src" / "ui" / "dist" / "index.html").write_text("x")
    (tmp_path / ".env").write_text("A=1")
    present = su.detect(su.build_steps(env), env)
    for sid in ("git", "uv", "node", "pnpm", "claude", "gemini", "ollama", "ui-install", "ui-build", "env", "models"):
        assert present[sid], sid


def test_models_present_handles_latest_tag():
    assert su.models_present("NAME\nnomic-embed-text:latest a", ["nomic-embed-text", "qwen3:4b-instruct"]) == ["qwen3:4b-instruct"]


def test_model_names_read_env_and_big(tmp_path):
    env, _ = make(tmp_path, models="big")
    (tmp_path / ".env").write_text("LOCAL_MODEL=llama3.2:3b\n")
    assert su.model_names(env) == ["llama3.2:3b", "nomic-embed-text", su.BIG_MODEL]


def test_plan_yes_all_runs_every_missing_step(tmp_path):
    env, _ = make(tmp_path)
    steps = su.build_steps(env)
    present = su.detect(steps, env)
    chosen = su.decide(steps, present, env, yes=True, dry_run=False)
    assert chosen and all(chosen.values())
    assert "gemini" not in chosen               # optional: reported, never offered


def test_dry_run_asks_nothing_and_runs_nothing(tmp_path):
    env, fake = make(tmp_path)
    env.prompt = lambda q: pytest.fail("dry run must not ask")
    assert su.main(["--dry-run"], env=env) == 0
    assert not [c for c in fake.cmds if c[0] in ("winget", "npm", "uv", "pnpm")]
    assert any("Dry run" in ln for ln in env.lines)
    assert not (tmp_path / ".env").exists()


def test_per_step_decline(tmp_path):
    env, _ = make(tmp_path, Fake(have={"git", "uv", "node", "npx", "pnpm", "claude", "ollama"}, listing="NAME\nqwen3:4b-instruct a\nnomic-embed-text a"),
                  answers=["n"])
    (tmp_path / "src" / "ui" / "node_modules").mkdir(parents=True)
    steps = su.build_steps(env)
    present = su.detect(steps, env)
    chosen = su.decide(steps, present, env, yes=False, dry_run=False)
    assert chosen["deps"] is False                       # first question: declined
    assert all(chosen[k] is True for k in chosen if k != "deps")   # blank answer = default yes
    results = su.execute(steps, present, chosen, env)
    assert results["deps"][0] == su.SKIPPED and results["roots"][0] == su.SKIPPED   # roots needs deps


def test_optional_default_no_for_big_model_question(tmp_path):
    env, _ = make(tmp_path, Fake(have={"ollama"}), answers=[""] * 20)
    steps = su.build_steps(env)
    su.decide(steps, su.detect(steps, env), env, yes=False, dry_run=False)
    assert env.models == "small"


def test_failure_in_one_step_does_not_stop_others(tmp_path):
    fake = Fake(have={"winget", "node", "npx", "ollama", "uv", "git", "claude"}, fail={"winget"})
    env, _ = make(tmp_path, fake)
    steps = su.build_steps(env)
    steps = [s for s in steps if s.id in ("git", "ollama", "env")]
    present = {s.id: False for s in steps}
    results = su.execute(steps, present, {s.id: True for s in steps}, env)
    assert results["git"][0] == su.FAILED and "administrator" in results["git"][1]
    assert results["ollama"][0] == su.FAILED
    assert results["env"][0] == su.DONE and (tmp_path / ".env").exists()
    assert su.summary(steps, results, env) == 1


def test_offline_skips_network_steps(tmp_path):
    env, fake = make(tmp_path, Fake(online=False))
    steps = [s for s in su.build_steps(env) if s.id in ("git", "env")]
    results = su.execute(steps, {"git": False, "env": False}, {"git": True, "env": True}, env)
    assert results["git"] == (su.SKIPPED, "no network; re-run when online")
    assert results["env"][0] == su.DONE
    assert not fake.cmds


def test_commands_are_printed_before_running(tmp_path):
    env, fake = make(tmp_path, Fake(have={"winget"}))
    steps = [s for s in su.build_steps(env) if s.id == "git"]
    su.execute(steps, {"git": False}, {"git": True}, env)
    assert fake.cmds[0][:3] == ["winget", "install", "-e"]
    assert any(ln.strip().startswith("$ winget install") for ln in env.lines)


def test_install_commands_per_platform(tmp_path):
    env, _ = make(tmp_path, platform="darwin")
    assert su.pkg_install(env, "w", "b", "a") == [["brew", "install", "b"]]
    env.platform = "linux"
    assert su.pkg_install(env, "w", "b", "a")[0][:3] == ["sudo", "apt-get", "install"]


def test_env_created_without_overwrite_and_secrets_not_printed(tmp_path):
    (tmp_path / ".env.example").write_text("GOOGLE_API_KEY=\nKAI_HOME=C:\\x\nLOCAL_MODEL=m\n", encoding="utf-8")
    assert su.create_env_file(tmp_path, {"GOOGLE_API_KEY": "sekret"}) is True
    txt = (tmp_path / ".env").read_text()
    assert "GOOGLE_API_KEY=sekret" in txt and "KAI_HOME" not in txt and "LOCAL_MODEL=m" in txt
    (tmp_path / ".env").write_text("MINE=1\n")
    assert su.create_env_file(tmp_path, {"GOOGLE_API_KEY": "other"}) is False
    assert (tmp_path / ".env").read_text() == "MINE=1\n"


def test_env_step_hides_secrets_in_output(tmp_path):
    env, _ = make(tmp_path)
    env.secret = lambda q: "topsecretvalue"
    msg = su._env_step(env)
    assert "topsecretvalue" not in msg and not any("topsecretvalue" in ln for ln in env.lines)
    assert "topsecretvalue" in (tmp_path / ".env").read_text()


def test_register_roots_via_store(tmp_path):
    db, folder = tmp_path / ".kai" / "data" / "kai.db", tmp_path / ".kai" / "projects"
    assert su.read_roots(db) == []
    assert su.register_roots(db, folder) is True
    assert su.read_roots(db) == [str(folder)] and folder.is_dir()
    assert su.register_roots(db, tmp_path / "other") is False         # not empty: left alone
    assert su.read_roots(db) == [str(folder)]


def test_read_roots_ignores_garbage(tmp_path):
    db = tmp_path / "x.db"
    con = sqlite3.connect(db)
    con.execute("create table setting(key text primary key, value text)")
    con.execute("insert into setting values(?,?)", (su.ROOTS_KEY, json.dumps(["a"])))
    con.commit()
    con.close()
    assert su.read_roots(db) == ["a"]
    (tmp_path / "bad.db").write_text("not sqlite")
    assert su.read_roots(tmp_path / "bad.db") == []


def test_bmad_check_reports_missing_and_ok(tmp_path):
    env, _ = make(tmp_path, Fake(have={"git", "uv", "npx", "npm"}))
    assert "bmad-method 7.1.0" in su._bmad_check(env)
    env2, _ = make(tmp_path, Fake(have={"git"}))
    with pytest.raises(RuntimeError, match="uv, npx"):
        su._bmad_check(env2)


def test_claude_reminds_to_login_after_install(tmp_path):
    env, _ = make(tmp_path, Fake(have={"npm", "node"}))
    steps = [s for s in su.build_steps(env) if s.id in ("node", "claude")]
    su.execute(steps, {"node": True, "claude": False}, {"claude": True}, env)
    assert any("/login" in r for r in env.reminders)


def test_no_terminal_without_yes_is_refused(tmp_path, monkeypatch):
    env, _ = make(tmp_path)
    monkeypatch.setattr("sys.stdin.isatty", lambda: False, raising=False)
    assert su.main([], env=env) == 2

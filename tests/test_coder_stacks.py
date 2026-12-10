"""PC-27/C-H4: stack profiles (`coder.STACKS`) + workspace detection (`coder.detect_stack`), replacing the
old hardcoded pytest/npm/npx/node `--allowedTools` list."""
from tests.test_coder import FakeStream, result_line

from kai.coder import DEFAULT_STACK, STACKS, Coder, detect_stack
from kai.config import Config
from kai.store import Store


def test_stacks_cover_android_web_python_node():
    assert set(STACKS) == {"android", "web", "python", "node"}
    for tools in STACKS.values():
        assert all(t.startswith("Bash(") and t.endswith(":*)") for t in tools)


def test_android_stack_has_gradle_java_sdkmanager_adb():
    android = STACKS["android"]
    for tool in ("gradle", "java", "sdkmanager", "adb"):
        assert any(tool in t for t in android), tool


def test_web_stack_has_npm_npx_node_vite():
    web = STACKS["web"]
    for tool in ("npm", "npx", "node", "vite"):
        assert any(tool in t for t in web), tool


def test_python_stack_keeps_windows_venv_pytest_entries_verbatim():
    python = STACKS["python"]
    assert "Bash(python -m pytest:*)" in python
    assert "Bash(.venv/Scripts/python -m pytest:*)" in python
    assert any("uv" in t for t in python) and any("pip" in t for t in python)


def test_node_stack_has_npm_npx_node_only():
    node = STACKS["node"]
    for tool in ("npm", "npx", "node"):
        assert any(tool in t for t in node), tool
    assert not any("vite" in t for t in node)


def test_detect_android_from_build_gradle(tmp_path):
    (tmp_path / "build.gradle").write_text("// android", encoding="utf-8")
    assert detect_stack(tmp_path) == "android"


def test_detect_android_from_build_gradle_kts(tmp_path):
    (tmp_path / "build.gradle.kts").write_text("// android kts", encoding="utf-8")
    assert detect_stack(tmp_path) == "android"


def test_detect_python_from_pyproject(tmp_path):
    (tmp_path / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
    assert detect_stack(tmp_path) == "python"


def test_package_json_alone_defaults_to_node_not_web(tmp_path):
    (tmp_path / "package.json").write_text("{}", encoding="utf-8")
    assert detect_stack(tmp_path) == "node"


def test_package_json_plus_declared_web_gets_the_fuller_web_toolset(tmp_path):
    (tmp_path / "package.json").write_text("{}", encoding="utf-8")
    assert detect_stack(tmp_path, declared="web") == "web"


def test_gradle_takes_precedence_over_package_json(tmp_path):
    (tmp_path / "build.gradle").write_text("", encoding="utf-8")
    (tmp_path / "package.json").write_text("{}", encoding="utf-8")
    assert detect_stack(tmp_path) == "android"


def test_no_markers_falls_back_to_declared_stack(tmp_path):
    assert detect_stack(tmp_path, declared="node") == "node"


def test_no_markers_and_no_declared_stack_falls_back_to_python_default(tmp_path):
    assert detect_stack(tmp_path) == DEFAULT_STACK == "python"


def test_unknown_declared_stack_still_falls_back_to_default(tmp_path):
    assert detect_stack(tmp_path, declared="rust") == DEFAULT_STACK


async def test_coder_run_plugs_in_detected_stacks_allowedtools(tmp_path):
    st = Store(tmp_path / "k.db")
    (tmp_path / "build.gradle").write_text("", encoding="utf-8")
    tid = st.create_task("cli", "me", "x")
    f = FakeStream([result_line()])
    c = Coder(Config(), st, run=f, git=lambda *a, **k: None)
    await c.run(tid, "build the app", repo=tmp_path)
    cmd = f.calls[0][0]
    i = cmd.index("--allowedTools")
    tail = cmd[i + 1:]
    assert any("gradle" in t for t in tail) and not any("pytest" in t for t in tail)


async def test_coder_run_explicit_stack_arg_skips_detection(tmp_path):
    st = Store(tmp_path / "k.db")  # no build.gradle/package.json/pyproject.toml in this workspace at all
    tid = st.create_task("cli", "me", "x")
    f = FakeStream([result_line()])
    c = Coder(Config(), st, run=f, git=lambda *a, **k: None)
    await c.run(tid, "build the app", repo=tmp_path, stack="android")
    cmd = f.calls[0][0]
    tail = cmd[cmd.index("--allowedTools") + 1:]
    assert any("gradle" in t for t in tail)

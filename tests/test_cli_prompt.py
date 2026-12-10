import json
import re
from pathlib import Path

from kai import aio
from kai.claude_llm import ClaudeLLM
from kai.coder import Coder
from kai.config import Config
from kai.delegate import Delegate
from kai.gemini_llm import GeminiLLM
from kai.store import Store


class FakeRun:
    def __init__(self, stdout=""):
        self.stdout = stdout
        self.cmd = None
        self.input = None

    async def __call__(self, cmd, timeout, env=None, cwd=None, input=None, **kw):
        self.cmd = cmd
        self.input = input
        return aio.ProcResult(0, self.stdout, "")


class FakeStream:
    def __init__(self, lines=()):
        self.lines = list(lines)
        self.cmd = None
        self.input = None

    async def __call__(self, cmd, *, idle_timeout, on_line, env=None, cwd=None, input=None, **kw):
        self.cmd = cmd
        self.input = input
        for line in self.lines:
            on_line(line)
        return aio.ProcResult(0, "".join(self.lines), "")


async def test_claude_llm_large_prompt_via_stdin_not_argv():
    prompt = "X" * 100_000
    fake = FakeRun(stdout=json.dumps({"result": "ok", "usage": {}}))
    llm = ClaudeLLM(Config(), run=fake)
    res = await llm("review", prompt)
    assert res == "ok"
    assert fake.cmd is not None
    assert "-p" in fake.cmd
    # Prompt is not in any argv element
    for arg in fake.cmd:
        assert prompt not in arg
    # Prompt is delivered via input (with system prompt prefix if any)
    assert fake.input is not None
    assert fake.input.endswith(prompt)


async def test_gemini_llm_large_prompt_via_stdin_not_argv():
    prompt = "Y" * 100_000
    fake = FakeRun(stdout=json.dumps({"result": "ok", "usage": {}}))
    llm = GeminiLLM(Config(), run=fake)
    res = await llm("vision", prompt)
    assert res == "ok"
    assert fake.cmd is not None
    assert "-p" in fake.cmd
    # Prompt is not in any argv element
    for arg in fake.cmd:
        assert prompt not in arg
    # Prompt is delivered via input
    assert fake.input is not None
    assert fake.input.endswith(prompt)


async def test_coder_stream_runner_receives_input(tmp_path):
    st = Store(tmp_path / "test.db")
    tid = st.create_task("cli", "me", "x")
    prompt = "Z" * 10_000
    init_line = json.dumps({"type": "system", "subtype": "init", "session_id": "s1"}) + "\n"
    res_line = json.dumps({"type": "result", "subtype": "success", "result": "done"}) + "\n"
    fake = FakeStream([init_line, res_line])
    coder = Coder(Config(), st, run=fake, git=lambda *a, **k: None)
    out = await coder.run(tid, prompt, repo=tmp_path)
    assert out == "done"
    assert fake.cmd is not None
    for arg in fake.cmd:
        assert prompt not in arg
    assert fake.input == prompt


async def test_delegate_stream_runner_receives_input(tmp_path):
    st = Store(tmp_path / "test_del.db")
    st.set_setting("delegate.roots", [str(tmp_path)])
    prompt = "W" * 10_000
    init_line = json.dumps({"type": "system", "subtype": "init", "session_id": "s2"}) + "\n"
    res_line = json.dumps({"type": "result", "subtype": "success", "result": "finished", "total_cost_usd": 0.01, "usage": {}}) + "\n"
    fake = FakeStream([init_line, res_line])
    d = Delegate(Config(), st, run=fake)
    job = await d.submit(prompt, str(tmp_path), mode="plan")
    await d.wait(job["id"])
    assert fake.cmd is not None
    for arg in fake.cmd:
        assert prompt not in arg
    assert fake.input == prompt


def test_guard_no_prompt_in_cli_argv():
    """Guard: scan src/kai/**/*.py to ensure no command line builds pass prompt via argv flag."""
    root = Path(__file__).resolve().parent.parent / "src" / "backend" / "kai"
    pattern = re.compile(r'"-p",\s*(prompt|full|text|p)\b')
    violations = []
    for py_file in root.rglob("*.py"):
        content = py_file.read_text(encoding="utf-8")
        for line_num, line in enumerate(content.splitlines(), start=1):
            if pattern.search(line):
                violations.append(f"{py_file.name}:{line_num}: {line.strip()}")
    assert not violations, "Found CLI prompt in argv flags:\n" + "\n".join(violations)

from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from kai.errors import install_handlers
from kai.library_api import make_library_api
from kai.skills import SkillLibrary
from kai.store import Store


class MockAudit:
    def __init__(self):
        self.records = []

    def record(self, actor, action, target="", **kw):
        self.records.append((actor, action, target, kw))


class MockComputer:
    def __init__(self):
        self.runs = []

    def run(self, cmd):
        self.runs.append(cmd)
        class Res:
            returncode = 0
            stdout = "42\n"
            stderr = ""
        return Res()


def test_skill_provenance_and_versioning(tmp_path: Path):
    lib = SkillLibrary(tmp_path)
    
    # 1. Add skill with provenance
    skill_text_v1 = (
        "---\n"
        "description: Formats markdown tables cleanly\n"
        "---\n"
        "Ensure columns are aligned with pipes."
    )
    lib.add_skill(
        name="table-formatter",
        text=skill_text_v1,
        source="task",
        created_by="agent:coder",
        source_task_id=101,
        kind="markdown",
    )

    meta = lib._meta("table-formatter")
    assert meta["version"] == 1
    assert meta["status"] == "active"
    assert meta["provenance"]["created_by"] == "agent:coder"
    assert meta["provenance"]["source_task_id"] == 101
    assert meta["hash"] == lib.content_hash(skill_text_v1)

    # 2. Edit skill -> bumps version to 2 and preserves history
    skill_text_v2 = (
        "---\n"
        "description: Formats markdown tables cleanly\n"
        "---\n"
        "Ensure columns are aligned with pipes and dashes."
    )
    v2 = lib.edit_skill("table-formatter", skill_text_v2, modified_by="user:admin")
    assert v2 == 2

    meta2 = lib._meta("table-formatter")
    assert meta2["version"] == 2
    assert meta2["hash"] == lib.content_hash(skill_text_v2)

    # Check history
    versions = lib.list_versions("table-formatter")
    assert len(versions) == 2
    assert versions[0]["version"] == 2
    assert versions[0]["is_current"] is True
    assert versions[1]["version"] == 1
    assert versions[1]["is_current"] is False

    # Check diff
    diff = lib.diff_versions("table-formatter", 1, 2)
    assert "+Ensure columns are aligned with pipes and dashes." in diff
    assert "-Ensure columns are aligned with pipes." in diff

    # 3. Rollback to v1
    v3 = lib.rollback("table-formatter", 1)
    assert v3 == 3
    rolled_back_text = lib.read_skill("table-formatter")
    assert "Ensure columns are aligned with pipes." in rolled_back_text
    assert "Ensure columns are aligned with pipes and dashes." not in rolled_back_text


def test_skill_test_run_sandbox_enforcement(tmp_path: Path):
    lib = SkillLibrary(tmp_path)
    
    # Code skill with python block
    code_skill = (
        "---\n"
        "description: Compute factorial\n"
        "---\n"
        "Here is the execution script:\n"
        "```python\n"
        "import math\n"
        "print(math.factorial(5))\n"
        "```\n"
    )
    lib.add_skill("calc-fact", code_skill, kind="code_sandbox")

    mock_comp = MockComputer()
    res = lib.test_run("calc-fact", computer=mock_comp)
    assert res["ok"] is True
    assert res["sandbox"] is True
    # Verify sandbox run command was executed
    assert len(mock_comp.runs) == 1
    assert mock_comp.runs[0][:2] == ["python", "-c"]


def test_skills_api_endpoints(tmp_path: Path):
    lib = SkillLibrary(tmp_path)
    store = Store(str(tmp_path / "test.db"))
    audit = MockAudit()

    lib.add_skill("summarizer", "---\ndescription: Summary\n---\nSummarize text concisely.")

    app = FastAPI()
    install_handlers(app)
    app.include_router(make_library_api(lib, store, audit))
    client = TestClient(app)

    # 1. Read skill
    res = client.get("/api/skills/summarizer")
    assert res.status_code == 200
    assert res.json()["name"] == "summarizer"

    # 2. Disable skill
    dis = client.post("/api/skills/summarizer/disable")
    assert dis.status_code == 200
    assert dis.json()["status"] == "disabled"

    # 3. Enable skill
    enb = client.post("/api/skills/summarizer/enable")
    assert enb.status_code == 200
    assert enb.json()["status"] == "active"

    # 4. Edit skill
    new_text = "---\ndescription: Summary v2\n---\nSummarize text into 3 bullets."
    edit_res = client.put("/api/skills/summarizer", json={"text": new_text})
    assert edit_res.status_code == 200
    assert edit_res.json()["version"] == 2

    # 5. List versions
    ver_res = client.get("/api/skills/summarizer/versions")
    assert ver_res.status_code == 200
    assert len(ver_res.json()["versions"]) == 2

    # 6. Diff versions
    diff_res = client.get("/api/skills/summarizer/diff?v1=1&v2=2")
    assert diff_res.status_code == 200
    assert "bullets" in diff_res.json()["diff"]

    # 7. Rollback
    rb_res = client.post("/api/skills/summarizer/rollback", json={"target_version": 1})
    assert rb_res.status_code == 200
    assert rb_res.json()["version"] == 3

    # 8. Test-run
    tr_res = client.post("/api/skills/summarizer/test-run")
    assert tr_res.status_code == 200
    assert tr_res.json()["ok"] is True

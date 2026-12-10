import subprocess

from kai.workspace import collect_evidence, ensure_workspace


def test_evidence_has_diff_and_test_output(tmp_path):
    ws = ensure_workspace(tmp_path / "ws")
    g = lambda *a: subprocess.run(["git", "-C", str(ws), *a], check=True, capture_output=True)
    g("switch", "-C", "task/7")
    (ws / "hello.py").write_text("print('hi')\n")
    (ws / "test_hello.py").write_text("def test_ok():\n    assert 1 == 1\n")
    g("add", "-A"); g("-c", "user.name=k", "-c", "user.email=k@l", "commit", "-qm", "work")
    ev = collect_evidence(ws, 7, base="master")
    assert "hello.py" in ev and "print('hi')" in ev
    assert "1 passed" in ev

def test_evidence_truncated(tmp_path):
    ws = ensure_workspace(tmp_path / "ws")
    g = lambda *a: subprocess.run(["git", "-C", str(ws), *a], check=True, capture_output=True)
    g("switch", "-C", "task/8")
    (ws / "big.txt").write_text("x" * 50000)
    g("add", "-A"); g("-c", "user.name=k", "-c", "user.email=k@l", "commit", "-qm", "big")
    assert len(collect_evidence(ws, 8, base="master", limit=3000)) <= 3200


def test_evidence_includes_uncommitted_and_untracked(tmp_path):
    ws = ensure_workspace(tmp_path / "ws")
    subprocess.run(["git", "-C", str(ws), "switch", "-C", "task/9"], check=True, capture_output=True)
    (ws / "new.py").write_text("print('uncommitted')" + chr(10))
    (ws / "test_new.py").write_text("def test_a():" + chr(10) + "    assert True" + chr(10))
    ev = collect_evidence(ws, 9, base="master")
    assert "new.py" in ev and "uncommitted" in ev

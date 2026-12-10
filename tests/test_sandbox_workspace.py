import os
import subprocess
import sys

import pytest

from kai.errors import Conflict, NotFound, Quota, Validation
from kai.sandbox.workspace import Workspace


@pytest.fixture
def ws(tmp_path):
    return Workspace(tmp_path / "ws", quota=10_000)


@pytest.mark.parametrize("bad", ["../x", "a/../../x", "..", "/etc/passwd", "C:/Windows/win.ini", "C:\\x", "//server/share/x",
                                 "a/b:stream", "nul", "con.txt", "COM1", "a/aux", "bad*name", "a/../..", "x\x00y",
                                 "trailing.", "space "])
def test_unsafe_paths_rejected(ws, bad):
    with pytest.raises(Validation):
        ws.resolve(bad)


def test_write_read_list_delete_roundtrip(ws):
    ws.write_text("notes/today.md", "hello")
    assert ws.read_text("notes/today.md") == ("hello", False)
    assert [e["path"] for e in ws.list("notes")] == ["notes/today.md"]
    assert ws.list()[0]["dir"] is True
    with pytest.raises(Conflict):
        ws.delete("notes")                  # non-empty needs recursive
    assert ws.count("notes") == 1
    ws.delete("notes", recursive=True)
    with pytest.raises(NotFound):
        ws.read_text("notes/today.md")
    with pytest.raises(Validation):
        ws.delete("")


def test_quota_enforced_and_replacing_counts_once(ws):
    ws.write_bytes("a.bin", b"x" * 6000)
    with pytest.raises(Quota):
        ws.write_bytes("b.bin", b"x" * 6000)
    ws.write_bytes("a.bin", b"y" * 9000)     # replacing own file is fine
    assert ws.used_bytes() == 9000


def test_read_truncation(ws):
    ws.write_bytes("big.txt", b"a" * 5000)
    data, trunc = ws.read_bytes("big.txt", limit=100)
    assert len(data) == 100 and trunc


@pytest.mark.skipif(sys.platform != "win32", reason="junctions are Windows only")
def test_junction_escape_is_rejected(ws, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("top secret")
    link = ws.base / "link"
    r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(outside)], capture_output=True)
    if r.returncode != 0:
        pytest.skip("cannot create a junction here")
    with pytest.raises(Validation):
        ws.read_text("link/secret.txt")
    assert all(e["name"] != "link" for e in ws.list())     # links are hidden from listings


def test_symlink_escape_is_rejected(ws, tmp_path):
    outside = tmp_path / "o.txt"
    outside.write_text("x")
    try:
        os.symlink(outside, ws.base / "sl")
    except (OSError, NotImplementedError):
        pytest.skip("symlinks not permitted for this user")
    with pytest.raises(Validation):
        ws.read_text("sl")


def test_copy_in_out(ws, tmp_path):
    src = tmp_path / "doc.pdf"
    src.write_bytes(b"%PDF-1.4")
    assert ws.copy_in(src, "docs/doc.pdf") == "docs/doc.pdf"
    out = ws.copy_out("docs/doc.pdf", tmp_path / "exported" / "doc.pdf")
    assert out.read_bytes() == b"%PDF-1.4"
    with pytest.raises(NotFound):
        ws.copy_in(tmp_path / "missing", "x")

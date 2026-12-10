"""Files in chat (P45-01): parse, chunk, embed, retrieve. Temporary and per-session."""
import datetime as dt

import pytest

from kai.attachments import Attachments, chunk_text, parse_file
from kai.errors import Validation
from kai.skills import hash_embed
from kai.store import Store


def embed(text):
    return "hash", hash_embed(text)


@pytest.fixture
def att(tmp_path):
    st = Store(tmp_path / "k.db")
    return Attachments(st, embed=embed, clock=lambda: dt.datetime(2026, 9, 26, 12, 0))


def test_chunk_text_overlaps_and_never_returns_empty():
    text = " ".join(f"word{i}" for i in range(600))
    chunks = chunk_text(text, size=400, overlap=50)
    assert len(chunks) > 3 and all(c.strip() for c in chunks)
    assert chunks[0].split()[-1] in chunks[1]          # overlap keeps context across the cut
    assert chunk_text("   ") == []


def test_parse_text_and_unknown_and_binary_rejected():
    assert "hello" in parse_file("a.txt", b"hello world")[0]
    assert "a,b" in parse_file("t.csv", b"a,b\n1,2")[0]
    with pytest.raises(Validation):
        parse_file("x.exe", b"MZ")
    with pytest.raises(Validation):
        parse_file("empty.txt", b"   ")


def test_add_search_returns_the_relevant_chunk(att):
    body = ("The school trip is on 14 October and costs 450 rupees per child. " * 20
            + "\n\n" + "Quarterly cloud spend rose by twelve percent because of GPU hours. " * 20)
    a = att.add("s1", "notes.txt", body.encode())
    assert a["chunks"] >= 2 and a["name"] == "notes.txt"
    hits = att.search("s1", "how much does the school trip cost", k=2)
    assert hits and "school trip" in hits[0]["text"]
    assert att.search("other-session", "school trip") == []      # sessions are isolated


def test_context_marks_excerpts_untrusted_and_is_bounded(att):
    att.add("s1", "a.txt", ("alpha beta gamma " * 400).encode())
    ctx = att.context("s1", "alpha", max_chars=1500)
    assert "a.txt" in ctx and len(ctx) <= 1700
    assert "untrusted" in ctx.lower()
    assert att.context("empty", "anything") == ""


def test_duplicate_and_limits(att):
    att.add("s1", "a.txt", b"same content here")
    again = att.add("s1", "b.txt", b"same content here")
    assert len(att.list("s1")) == 1 and again["duplicate"] is True
    with pytest.raises(Validation):
        att.add("s1", "big.txt", b"x " * 6_000_000)              # > 10 MB


def test_delete_and_purge(att):
    a = att.add("s1", "a.txt", b"first file text")
    att.delete("s1", a["id"])
    assert att.list("s1") == [] and att.search("s1", "first") == []
    att.add("s2", "b.txt", b"second file text")
    att.clock = lambda: dt.datetime(2026, 10, 20)                # 24 days later
    assert att.purge_expired(days=14) == 1 and att.list("s2") == []


def test_drop_session_removes_everything(att):
    att.add("s1", "a.txt", b"some text to keep")
    att.drop_session("s1")
    assert att.list("s1") == []

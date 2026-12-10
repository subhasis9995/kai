"""PD-34 / DB-P3: document RAG - chunk + embed into doc_chunk, cited search, re-index only on content change."""
import io
import re
import zlib

import pytest

from kai.docrag import DocIndex, chunk_pages, register_doc_tools
from kai.store import Store
from kai.tools_registry import ToolRegistry


def emb(text):
    v = [0.0] * 2048
    for w in re.findall(r"[a-z0-9]+", text.lower()):
        v[zlib.crc32(w.encode()) % 2048] += 1.0
    return "t:2048", v


def pdf_bytes(pages):
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    for t in pages:
        c.drawString(72, 720, t)
        c.showPage()
    c.save()
    return buf.getvalue()


@pytest.fixture
def idx(tmp_path):
    return DocIndex(Store(tmp_path / "d.db"), emb)


def test_chunker_respects_size_overlap_and_pages():
    text = " ".join(f"word{i}" for i in range(1200))
    ch = chunk_pages([(3, text)], size=500, overlap=50)
    assert len(ch) > 3 and all(c["page"] == 3 for c in ch) and all(len(c["text"]) <= 520 for c in ch)
    assert ch[0]["text"][-30:].split()[-1] in ch[1]["text"]   # overlap carries context


def test_pdf_answer_cites_page(idx):
    data = pdf_bytes(["Introduction and scope of the lease agreement.", "The monthly rent is 42000 rupees payable on the first.", "Termination requires ninety days notice."])
    assert idx.index_bytes("lease.pdf", data)["status"] == "indexed"
    hit = idx.search("how much is the monthly rent", k=2)[0]
    assert hit["doc"] == "lease.pdf" and hit["page"] == 2 and "42000" in hit["text"]


def test_unchanged_file_does_not_reindex_edited_does(idx):
    a = b"alpha beta gamma delta " * 40
    assert idx.index_bytes("notes.txt", a)["status"] == "indexed"
    n = idx.st.conn.execute("select max(id) m from doc_chunk").fetchone()["m"]
    assert idx.index_bytes("notes.txt", a)["status"] == "unchanged"
    assert idx.st.conn.execute("select max(id) m from doc_chunk").fetchone()["m"] == n   # no rows rewritten
    assert idx.index_bytes("notes.txt", a + b" epsilon zeta " * 30)["status"] == "indexed"
    assert idx.st.conn.execute("select count(distinct doc) c from doc_chunk").fetchone()["c"] == 1   # old chunks replaced
    assert idx.search("epsilon zeta", k=1)[0]["doc"] == "notes.txt"


def test_remove_and_list(idx):
    idx.index_bytes("a.txt", b"hello world " * 30)
    assert [d["name"] for d in idx.docs()] == ["a.txt"]
    idx.remove("a.txt")
    assert idx.docs() == [] and idx.search("hello") == []


async def test_search_docs_tool_is_read_untrusted_and_probe_gated(idx):
    idx.index_bytes("a.txt", b"the rent is 42000 rupees " * 20)
    degraded = lambda t: emb(t)   # noqa: E731
    degraded.meta = lambda: {"degraded": True}
    reg = ToolRegistry()
    assert register_doc_tools(reg, DocIndex(idx.st, degraded)) == []   # hash fallback serving -> honest degrade, no tool
    assert not reg.has("search_docs") and "search_docs" in reg.degraded()
    assert register_doc_tools(reg, idx) == ["search_docs"]
    t = reg.get("search_docs")
    assert t.risk.name == "READ" and t.untrusted_output is True
    out = await reg.call("search_docs", {"query": "rent rupees"})
    assert "a.txt" in out.text and "p.1" in out.text

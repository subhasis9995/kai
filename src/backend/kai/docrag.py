"""Document RAG (DB-P3): PDFs, attachments and mail bodies are chunked (~500 tokens, 50 overlap), embedded into `doc_chunk`
and found again with citations `{doc, page, text}`. A file is re-indexed only when its content hash changes. File text is
UNTRUSTED data - the `search_docs` tool says so, so a run that reads it is tainted."""
import datetime
import hashlib
import json

from pydantic import BaseModel, Field

from .attachments import chunk_text
from .documents.parsing import parse_pages
from .memory import _cos
from .store import dbcall
from .tools_registry import Risk, Tool, Untrusted

SIZE, OVERLAP = 2000, 200   # characters ~ 500 / 50 tokens
SCHEMA = """
create table if not exists doc_index(
  doc text primary key, sha text not null, chunks integer not null, indexed_at text not null);
create table if not exists doc_chunk(
  id integer primary key autoincrement, doc text not null, page integer not null, ord integer not null,
  text text not null, tag text not null, vec text not null);
create index if not exists doc_chunk_doc on doc_chunk(doc);
"""


def chunk_pages(pages, size=SIZE, overlap=OVERLAP) -> list[dict]:
    return [{"page": p, "text": c} for p, t in pages for c in chunk_text(t, size, overlap)]


class DocIndex:
    def __init__(self, store, embed):
        self.st, self.embed = store, embed
        store.conn.executescript(SCHEMA)

    def available(self) -> bool:
        """False while only the offline hash embedding is serving: semantic search over documents would be a pretence."""
        meta = getattr(self.embed, "meta", None)
        return not (meta and meta().get("degraded"))

    @dbcall
    def index_pages(self, doc, pages, sha) -> dict:
        row = self.st.conn.execute("select sha from doc_index where doc=?", (doc,)).fetchone()
        if row and row["sha"] == sha:
            return {"doc": doc, "status": "unchanged"}
        chunks = chunk_pages(pages)
        rows = []
        for i, c in enumerate(chunks):
            tag, vec = self.embed(c["text"])
            rows.append((doc, c["page"], i, c["text"], tag, json.dumps(vec)))
        with self.st.conn:
            self.st.conn.execute("delete from doc_chunk where doc=?", (doc,))
            self.st.conn.executemany("insert into doc_chunk(doc,page,ord,text,tag,vec) values(?,?,?,?,?,?)", rows)
            self.st.conn.execute("insert or replace into doc_index(doc,sha,chunks,indexed_at) values(?,?,?,?)",
                                 (doc, sha, len(rows), datetime.datetime.now(datetime.UTC).isoformat()))
        return {"doc": doc, "status": "indexed", "chunks": len(rows)}

    def index_text(self, doc, text) -> dict:
        return self.index_pages(doc, [(1, text)], hashlib.sha256(text.encode()).hexdigest())

    def index_bytes(self, name, data) -> dict:
        return self.index_pages(name, parse_pages(name, data), hashlib.sha256(data).hexdigest())

    @dbcall
    def remove(self, doc):
        with self.st.conn:
            self.st.conn.execute("delete from doc_chunk where doc=?", (doc,))
            self.st.conn.execute("delete from doc_index where doc=?", (doc,))

    @dbcall
    def docs(self) -> list[dict]:
        return [{"name": r["doc"], "chunks": r["chunks"], "indexed_at": r["indexed_at"]}
                for r in self.st.conn.execute("select * from doc_index order by doc")]

    @dbcall
    def search(self, query, k=4, min_sim=0.1) -> list[dict]:
        tag, q = self.embed(query)
        scored = []
        for r in self.st.conn.execute("select doc,page,text,tag,vec,id from doc_chunk"):
            if r["tag"] != tag:   # a different embedding model: never compared (re-index to refresh)
                continue
            s = _cos(q, json.loads(r["vec"]))
            if s >= min_sim:
                scored.append((s, r))
        scored.sort(key=lambda x: -x[0])
        return [{"doc": r["doc"], "page": r["page"], "text": r["text"], "score": round(s, 3)} for s, r in scored[:k]]


class SearchDocsArgs(BaseModel):
    query: str = Field(max_length=300)
    k: int = Field(4, ge=1, le=10)


def register_doc_tools(reg, index: DocIndex) -> list[str]:
    """`search_docs` (READ, untrusted output). Probe: not registered while only the hash fallback embeds (ADR-008 D5)."""
    def search_docs(query: str, k: int = 4) -> Untrusted:
        hits = index.search(query, k)
        return Untrusted("documents", "\n".join(f"[{h['doc']} p.{h['page']}] {h['text'][:600]}" for h in hits)
                         or "No matching passages in your documents.", data=hits)

    tool = Tool("search_docs", "Search the user's indexed documents (PDFs, attachments, mail) and return cited passages as [file p.N].",
                SearchDocsArgs, Risk.READ, search_docs, untrusted_output=True)
    reg.register(tool, replace=True, probe=index.available, degraded_reason="document search needs the embedding model (offline fallback is serving)")
    return ["search_docs"] if reg.has("search_docs") else []

"""Document store (A-DOC1): files with sha256 de-duplication, source tracking and a searchable text index."""
from __future__ import annotations

import datetime
import hashlib
import io
import logging
import re
import uuid
from pathlib import Path

from ..errors import NotFound, Quota, Validation
from ..store import dbcall

log = logging.getLogger("kai.documents")
SCHEMA = """
create table if not exists document(
  id text primary key, name text not null, mime text not null, sha256 text not null, size integer not null,
  source text not null default 'upload', source_ref text not null default '', path text not null,
  pages integer, text text not null default '', created text not null);
create index if not exists document_sha on document(sha256);
"""
MAX_BYTES = 50 * 1024 ** 2
TEXT_CAP = 200_000
KNOWN = {".pdf": "application/pdf", ".csv": "text/csv", ".txt": "text/plain", ".md": "text/markdown", ".json": "application/json",
         ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}
MAGIC = {".pdf": b"%PDF-", ".png": b"\x89PNG", ".jpg": b"\xff\xd8\xff", ".jpeg": b"\xff\xd8\xff"}


def safe_name(name: str) -> str:
    n = re.sub(r"[^A-Za-z0-9._ -]", "_", Path(name or "document").name).strip(" .")[:100]
    return n or "document"


def extract_text(data: bytes, name: str) -> tuple[str, int | None]:
    ext = Path(name).suffix.lower()
    if ext == ".pdf":
        try:
            from pypdf import PdfReader  # noqa: PLC0415 - keeps pypdf off the import path for non-pdf documents
            r = PdfReader(io.BytesIO(data))
            return "\n".join((p.extract_text() or "") for p in r.pages)[:TEXT_CAP], len(r.pages)
        except Exception:  # noqa: BLE001 - corrupt/encrypted pdf: keep the file, no text
            log.warning("could not extract text from %s", name, exc_info=True)
            return "", None
    if ext in (".csv", ".txt", ".md", ".json"):
        return data.decode("utf-8", errors="replace")[:TEXT_CAP], None
    return "", None


class Documents:
    def __init__(self, store, root, audit=None, max_total=4 * 1024 ** 3):
        self.st, self.root, self.audit, self.max_total = store, Path(root), audit, max_total
        self.root.mkdir(parents=True, exist_ok=True)
        store.conn.executescript(SCHEMA)

    @dbcall
    def add(self, name: str, data: bytes, *, source="upload", source_ref="", mime="") -> dict:
        name = safe_name(name)
        ext = Path(name).suffix.lower()
        if ext not in KNOWN:
            raise Validation(f"file type {ext or '(none)'} is not supported", f"Supported: {', '.join(sorted(KNOWN))}")
        if len(data) > MAX_BYTES:
            raise Quota("file is too large (max 50 MB)")
        if ext in MAGIC and not data.startswith(MAGIC[ext]):
            raise Validation("the file content does not match its type")
        digest = hashlib.sha256(data).hexdigest()
        dup = self.st.conn.execute("select id from document where sha256=? and name=?", (digest, name)).fetchone()
        if dup:
            d = self.get(dup["id"])
            d["duplicate"] = True
            return d
        if self.total_bytes() + len(data) > self.max_total:
            raise Quota("the document store is full")
        text, pages = extract_text(data, name)
        path = self.root / f"{digest[:16]}_{name}"
        path.write_bytes(data)
        did = uuid.uuid4().hex[:12]
        with self.st.conn:
            self.st.conn.execute(
                "insert into document(id,name,mime,sha256,size,source,source_ref,path,pages,text,created) values(?,?,?,?,?,?,?,?,?,?,?)",
                (did, name, mime or KNOWN[ext], digest, len(data), source, source_ref[:200], str(path), pages, text,
                 datetime.datetime.now(datetime.UTC).isoformat()))
        if self.audit:
            self.audit.record("system", "document.add", name[:60], meta={"bytes": len(data), "source": source})
        return self.get(did)

    @dbcall
    def add_from_path(self, path, *, source="browser", source_ref="") -> dict:
        p = Path(path)
        return self.add(p.name.split("_", 1)[-1] if re.match(r"^[0-9a-f]{16}_", p.name) else p.name, p.read_bytes(),
                        source=source, source_ref=source_ref)

    @dbcall
    def get(self, did: str) -> dict:
        r = self.st.conn.execute("select * from document where id=?", (did,)).fetchone()
        if r is None:
            raise NotFound(f"document {did} not found")
        d = dict(r)
        d.pop("text")
        d["duplicate"] = False
        return d

    @dbcall
    def read_bytes(self, did: str) -> bytes:
        d = self.get(did)
        try:
            return Path(d["path"]).read_bytes()
        except OSError as e:
            raise NotFound("the document file is missing", "It may have been deleted outside the app") from e

    @dbcall
    def text(self, did: str) -> str:
        r = self.st.conn.execute("select text from document where id=?", (did,)).fetchone()
        if r is None:
            raise NotFound(f"document {did} not found")
        return r["text"]

    @dbcall
    def list(self, q: str = "", source: str = "", limit=100) -> list[dict]:
        sql, args = "select id from document where 1=1", []
        if source:
            sql += " and source=?"
            args.append(source)
        if q:
            like = "%" + q.lower().replace("%", "").replace("_", "") + "%"
            sql += " and (lower(name) like ? or lower(text) like ?)"
            args += [like, like]
        return [self.get(r["id"]) for r in self.st.conn.execute(sql + " order by created desc limit ?", (*args, limit))]

    @dbcall
    def snippet(self, did: str, q: str, width=140) -> str:
        t = self.text(did)
        i = t.lower().find(q.lower())
        return t[:width] if i < 0 else t[max(0, i - 40): max(0, i - 40) + width]

    @dbcall
    def delete(self, did: str):
        d = self.get(did)
        with self.st.conn:
            self.st.conn.execute("delete from document where id=?", (did,))
        try:
            Path(d["path"]).unlink(missing_ok=True)
        except OSError:
            log.warning("could not delete %s", d["path"], exc_info=True)
        if self.audit:
            self.audit.record("user", "document.delete", d["name"][:60])

    @dbcall
    def total_bytes(self) -> int:
        return self.st.conn.execute("select coalesce(sum(size),0) s from document").fetchone()["s"]

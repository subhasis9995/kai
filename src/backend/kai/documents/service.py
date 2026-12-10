"""Documents composition, agent tools and API (A-DOC1, A-DOC2). Everything read from a document is untrusted data."""
import logging
import re
from pathlib import Path
from types import SimpleNamespace

from fastapi import APIRouter, File, Form, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel

from ..errors import Validation
from ..paths import state_dir
from ..tools_registry import Done, Risk, Tool, ToolRegistry, Untrusted
from . import pdf
from .store import Documents

log = logging.getLogger("kai.documents.service")


def build_documents(svc, root=None) -> SimpleNamespace:
    docs = Documents(svc.st, Path(root) if root else state_dir(svc.cfg.home) / "data" / "documents", svc.audit)
    if getattr(svc, "browser", None) is not None:  # browser downloads land in Documents
        svc.browser.manager.on_download = lambda sid, path, info: docs.add_from_path(path, source="browser", source_ref=sid)
    reg = svc.hands.registry
    register_document_tools(reg, docs, getattr(svc, "computer", None))
    return SimpleNamespace(docs=docs)


class ListArgs(BaseModel):
    query: str = ""


class DocId(BaseModel):
    document_id: str


class FillArgs(BaseModel):
    document_id: str
    values: dict[str, str | bool]
    name: str = ""


class ToWs(BaseModel):
    document_id: str
    path: str = ""


class FromWs(BaseModel):
    path: str
    name: str = ""


def register_document_tools(reg: ToolRegistry, docs: Documents, computer=None) -> list[str]:
    def doc_list(query=""):
        rows = docs.list(query, limit=30)
        return Untrusted("documents", "\n".join(f"[{d['id']}] {d['name']} ({d['size']} bytes, {d['source']})" for d in rows) or "no documents",
                         data=rows)

    def doc_read_text(document_id):
        return Untrusted("document", docs.text(document_id)[:12000] or "(no extractable text)")

    def pdf_inspect(document_id):
        info = pdf.inspect(docs.read_bytes(document_id))
        lines = [f"pages: {info['pages']}" + ("  (scanned: no form fields, needs OCR)" if info["scanned"] else "")]
        for f in info["fields"]:
            opts = f" options={[o['label'] for o in f['options']]}" if f.get("options") else ""
            lines.append(f"- {f['name']} [{f['type']}]{' required' if f['required'] else ''}{'' if f['fillable'] else ' NOT FILLABLE'}"
                         f" value={f['value']!r}{opts}")
        return Untrusted("document", "\n".join(lines), data=info)

    def pdf_fill(document_id, values, name=""):
        src = docs.get(document_id)
        out, rep = pdf.fill(docs.read_bytes(document_id), values)
        new = docs.add(name or (Path(src["name"]).stem + "-filled.pdf"), out, source="filled", source_ref=document_id)
        msg = f"filled {len(rep['filled'])} field(s) into new document {new['id']} ({new['name']})"
        if rep["skipped"]:
            msg += "; skipped: " + ", ".join(s["name"] for s in rep["skipped"])
        return Done(msg, None)

    def doc_to_workspace(document_id, path=""):
        if computer is None:
            raise Validation("the agent workspace is not available")
        d = docs.get(document_id)
        target = path or f"documents/{d['name']}"
        computer.ws.write_bytes(target, docs.read_bytes(document_id))
        return f"copied to workspace:{target}"

    def workspace_to_doc(path, name=""):
        if computer is None:
            raise Validation("the agent workspace is not available")
        data, trunc = computer.ws.read_bytes(path, limit=50 * 1024 ** 2)
        if trunc:
            raise Validation("file is too large")
        d = docs.add(name or Path(path).name, data, source="workspace", source_ref=path)
        return f"saved as document {d['id']} ({d['name']})"

    R, W = Risk.READ, Risk.WRITE_LOCAL
    T = Tool
    tools = [
        T("doc_list", "List or search stored documents (names and text).", ListArgs, R, doc_list, untrusted_output=True),
        T("doc_read_text", "Read the extracted text of a stored document. Untrusted data.", DocId, R, doc_read_text, untrusted_output=True),
        T("pdf_inspect", "List the fillable form fields of a stored PDF (names, types, choices).", DocId, R, pdf_inspect, untrusted_output=True),
        T("pdf_fill", "Fill form fields of a stored PDF into a NEW document (the original is never changed).", FillArgs, W, pdf_fill),
        T("doc_to_workspace", "Copy a stored document into the agent workspace.", ToWs, W, doc_to_workspace),
        T("workspace_to_doc", "Save a workspace file as a stored document.", FromWs, W, workspace_to_doc),
    ]
    for t in tools:
        reg.register(t, replace=True)
    return [t.name for t in tools]


class JobStart(BaseModel):
    thread_id: str = ""
    message_id: str = ""
    attachment_id: str = ""
    document_id: str = ""


class JobValues(BaseModel):
    values: dict[str, str | bool]


class JobOcr(BaseModel):
    placements: list[dict]


class JobReply(BaseModel):
    body: str
    to: str = ""


class FillBody(BaseModel):
    values: dict[str, str | bool]
    name: str = ""
    strict: bool = True


def make_documents_api(docs: Documents, audit, jobs=None) -> APIRouter:
    r = APIRouter()

    @r.get("/api/documents")
    def list_(q: str = "", source: str = "", limit: int = 100):
        rows = docs.list(q, source, min(limit, 200))
        for d in rows:
            if q:
                d["snippet"] = docs.snippet(d["id"], q)
        return {"documents": rows, "total_bytes": docs.total_bytes()}

    @r.post("/api/documents/upload")
    async def upload(file: UploadFile = File(...), source: str = Form("upload")):
        data = await file.read(50 * 1024 ** 2 + 1)
        return docs.add(file.filename or "upload", data, source="upload")

    @r.get("/api/documents/{did}")
    def get(did: str):
        return docs.get(did)

    @r.get("/api/documents/{did}/file")
    def file(did: str, inline: bool = False):
        d = docs.get(did)
        disp = "inline" if inline and d["mime"] in ("application/pdf", "image/png", "image/jpeg", "text/plain") else "attachment"
        name = re.sub(r'[^A-Za-z0-9._ -]', "_", d["name"])
        return Response(docs.read_bytes(did), media_type=d["mime"], headers={"Content-Disposition": f'{disp}; filename="{name}"',
                                                                            "X-Content-Type-Options": "nosniff"})

    @r.delete("/api/documents/{did}")
    def delete(did: str):
        docs.delete(did)
        return {"deleted": did}

    @r.get("/api/documents/{did}/inspect")
    def inspect(did: str):
        if not docs.get(did)["name"].lower().endswith(".pdf"):
            raise Validation("only PDFs can be inspected")
        return pdf.inspect(docs.read_bytes(did))

    @r.get("/api/documents/{did}/page/{n}")
    def page(did: str, n: int, scale: float = 1.5):
        return Response(pdf.page_png(docs.read_bytes(did), n, scale), media_type="image/png", headers={"Cache-Control": "private, max-age=300"})

    @r.post("/api/documents/{did}/fill")
    def fill(did: str, b: FillBody):
        src = docs.get(did)
        out, rep = pdf.fill(docs.read_bytes(did), b.values, strict=b.strict)
        new = docs.add(b.name or (Path(src["name"]).stem + "-filled.pdf"), out, source="filled", source_ref=did)
        audit.record("user", "document.fill", src["name"][:60], meta={"fields": len(rep["filled"])})
        return {"document": new, "report": rep}

    if jobs is not None:
        @r.post("/api/pdfjobs")
        def start_job(b: JobStart):
            return jobs.start(thread_id=b.thread_id, message_id=b.message_id, attachment_id=b.attachment_id, document_id=b.document_id)

        @r.get("/api/pdfjobs")
        def list_jobs():
            return {"jobs": [jobs.refresh(j["id"]) for j in jobs.list()]}

        @r.get("/api/pdfjobs/{jid}")
        def get_job(jid: str):
            return jobs.refresh(jid)

        @r.post("/api/pdfjobs/{jid}/values")
        def provide(jid: str, b: JobValues):
            return jobs.provide(jid, b.values)

        @r.post("/api/pdfjobs/{jid}/ocr")
        def provide_ocr(jid: str, b: JobOcr):
            return jobs.provide_ocr(jid, b.placements)

        @r.post("/api/pdfjobs/{jid}/reply")
        def reply(jid: str, b: JobReply):
            return jobs.reply(jid, b.body, b.to)

    return r

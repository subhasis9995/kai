"""PDF job workflow (A-DOC4): email attachment -> inspect -> ask the user -> fill a copy -> preview -> reply -> review -> receipt.

Each state is stored, so a restart, a review, or the user coming back later resumes exactly where it stopped.
Form values are dropped from the database as soon as the filled copy exists, and never written to logs or audit."""
from __future__ import annotations

import datetime
import json
import logging
import re
import uuid

from ..errors import Conflict, NotFound, Validation
from ..policy import Ctx
from ..store import dbcall
from . import ocr, pdf

log = logging.getLogger("kai.documents.job")
SCHEMA = """
create table if not exists pdf_job(
  id text primary key, status text not null, source_doc text, filled_doc text, thread_id text not null default '',
  message_id text not null default '', reply_to text not null default '', subject text not null default '',
  in_reply_to text not null default '', fields text not null default '[]', values_json text not null default '{}',
  review_id text, error text not null default '', created text not null, updated text not null);
"""
STATES = ("needs_input", "needs_ocr", "preview", "awaiting_review", "sent", "rejected", "failed")


def _now():
    return datetime.datetime.now(datetime.UTC).isoformat()


def _addr(header: str) -> str:
    m = re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", header or "")
    return m.group(0) if m else ""


class PdfJobs:
    def __init__(self, store, docs, mail, executor, audit=None):
        self.st, self.docs, self.mail, self.ex, self.audit = store, docs, mail, executor, audit
        store.conn.executescript(SCHEMA)

    # ---- persistence
    @dbcall
    def get(self, jid: str) -> dict:
        r = self.st.conn.execute("select * from pdf_job where id=?", (jid,)).fetchone()
        if r is None:
            raise NotFound(f"pdf job {jid} not found")
        d = dict(r)
        d["fields"] = json.loads(d["fields"])
        d.pop("values_json", None)
        return d

    @dbcall
    def list(self, limit=30) -> list[dict]:
        return [self.get(r["id"]) for r in self.st.conn.execute("select id from pdf_job order by created desc limit ?", (limit,))]

    def _set(self, jid, **cols):
        cols["updated"] = _now()
        sets = ",".join(f"{k}=?" for k in cols)
        vals = [json.dumps(v) if isinstance(v, (list, dict)) else v for v in cols.values()]
        with self.st.conn:
            self.st.conn.execute(f"update pdf_job set {sets} where id=?", (*vals, jid))

    # ---- 1. start
    @dbcall
    def start(self, *, thread_id="", message_id="", attachment_id="", document_id="") -> dict:
        jid = uuid.uuid4().hex[:10]
        meta = {"thread_id": thread_id, "message_id": message_id, "reply_to": "", "subject": "", "in_reply_to": ""}
        if document_id:
            doc = self.docs.get(document_id)
        else:
            if not thread_id:
                raise Validation("give a mail thread or a document")
            msgs = self.mail.get_thread(thread_id)
            pick = None
            for m in msgs:
                if message_id and m["id"] != message_id:
                    continue
                for a in m["attachments"]:
                    if (attachment_id and a["id"] == attachment_id) or (not attachment_id and a["filename"].lower().endswith(".pdf")):
                        pick = (m, a)
                        break
                if pick:
                    break
            if pick is None:
                raise NotFound("no PDF attachment found in that email", "Open the email and check it has a PDF")
            m, a = pick
            meta.update(message_id=m["id"], reply_to=_addr(m["from"]), in_reply_to=m.get("message_id", ""),
                        subject=m["subject"] if m["subject"].lower().startswith("re:") else "Re: " + m["subject"])
            doc = self.docs.add(a["filename"], self.mail.attachment(m["id"], a["id"]), source="mail", source_ref=m["id"])
        with self.st.conn:
            self.st.conn.execute(
                "insert into pdf_job(id,status,source_doc,thread_id,message_id,reply_to,subject,in_reply_to,created,updated) "
                "values(?,?,?,?,?,?,?,?,?,?)",
                (jid, "needs_input", doc["id"], meta["thread_id"], meta["message_id"], meta["reply_to"], meta["subject"],
                 meta["in_reply_to"], _now(), _now()))
        self._audit("pdfjob.start", jid)
        return self._inspect(jid, doc)

    def _inspect(self, jid, doc) -> dict:
        try:
            info = pdf.inspect(self.docs.read_bytes(doc["id"]))
        except Validation as e:
            self._set(jid, status="failed", error=e.message)
            return self.get(jid)
        if info["fields"]:
            self._set(jid, status="needs_input", fields=[f for f in info["fields"] if f["fillable"]])
        elif info["scanned"]:
            ok, why = ocr.engine_available()
            self._set(jid, status="needs_ocr", error="" if ok else why)
        else:
            self._set(jid, status="failed", error="This PDF has no form fields to fill")
        return self.get(jid)

    # ---- 2. values -> filled copy
    @dbcall
    def provide(self, jid: str, values: dict) -> dict:
        job = self.get(jid)
        if job["status"] not in ("needs_input", "preview"):
            raise Conflict(f"job is {job['status']}")
        missing = [f["name"] for f in job["fields"] if f["required"] and not str(values.get(f["name"], "")).strip()]
        if missing:
            raise Validation("required fields are missing: " + ", ".join(missing), "Fill them in and try again")
        src = self.docs.get(job["source_doc"])
        out, rep = pdf.fill(self.docs.read_bytes(src["id"]), values)
        name = re.sub(r"\.pdf$", "", src["name"], flags=re.I) + "-filled.pdf"
        new = self.docs.add(name, out, source="filled", source_ref=src["id"])
        self._set(jid, status="preview", filled_doc=new["id"], values_json="{}")   # values live only in the PDF now
        self._audit("pdfjob.fill", jid, meta={"fields": len(rep["filled"])})
        j = self.get(jid)
        j["report"] = rep
        return j

    @dbcall
    def provide_ocr(self, jid: str, placements: list[dict]) -> dict:
        """Scanned form: the user confirmed positions in the viewer; stamp the text into the blanks."""
        job = self.get(jid)
        if job["status"] not in ("needs_ocr", "preview"):
            raise Conflict(f"job is {job['status']}")
        src = self.docs.get(job["source_doc"])
        out = ocr.overlay_fill(self.docs.read_bytes(src["id"]), placements)
        new = self.docs.add(re.sub(r"\.pdf$", "", src["name"], flags=re.I) + "-filled.pdf", out, source="filled", source_ref=src["id"])
        self._set(jid, status="preview", filled_doc=new["id"])
        return self.get(jid)

    # ---- 3. reply (review-gated)
    @dbcall
    def reply(self, jid: str, body: str, to: str = "", user_text: str = "") -> dict:
        job = self.get(jid)
        if job["status"] != "preview" or not job["filled_doc"]:
            raise Conflict("fill the form and check the preview first")
        recipient = to or job["reply_to"]
        if not recipient:
            raise Validation("who should receive the filled form?", "Give a recipient")
        args = {"to": [recipient], "subject": job["subject"] or "Filled form", "body": body,
                "thread_id": job["thread_id"], "in_reply_to": job["in_reply_to"], "attachment_doc_ids": [job["filled_doc"]]}
        res = self.ex.execute("mail_send", args, Ctx(user_text=user_text or f"reply to {recipient} with the filled form"))
        if res.status == "review":
            self._set(jid, status="awaiting_review", review_id=res.review_id)
        elif res.status == "ok":
            self._set(jid, status="sent")
        else:
            raise Validation(res.reason or "could not prepare the reply", res.error_code or "")
        self._audit("pdfjob.reply", jid, outcome="skipped" if res.status == "review" else "ok")
        return self.get(jid)

    @dbcall
    def refresh(self, jid: str) -> dict:
        """Sync with the review outcome (called by the API when the user decided in Activity)."""
        job = self.get(jid)
        if job["status"] == "awaiting_review" and job["review_id"]:
            row = self.st.conn.execute("select status from review where id=?", (job["review_id"],)).fetchone()
            s = row["status"] if row else ""
            if s == "executed":
                self._set(jid, status="sent")
            elif s in ("rejected", "expired", "superseded"):
                self._set(jid, status="rejected", error=f"review {s}")
            elif s in ("uncertain", "failed"):
                self._set(jid, status="failed", error=f"send {s}: check your mail before retrying")
        return self.get(jid)

    def _audit(self, action, target, outcome="ok", meta=None):
        if self.audit:
            self.audit.record("user", action, target, outcome=outcome, meta=meta)

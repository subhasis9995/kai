"""WhatsApp Cloud API + Email adapters, and inbox/docs ingestion into draft skills."""
import datetime
import inspect
import json
import re
import shutil
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import PlainTextResponse

from . import aio
from .approvals import scan_injection
from .channels import http_call
from .paths import skills_dir, state_dir
from .store import Store


def _drop(log: Path, key: str):
    log.parent.mkdir(parents=True, exist_ok=True)
    with open(log, "a", encoding="utf-8") as f:
        f.write(f"{datetime.datetime.now().isoformat(timespec='seconds')} dropped {key}\n")


class WhatsAppAdapter:
    def __init__(self, token, phone_id, verify_token, allowed, dropped_log, client: httpx.AsyncClient | None):
        self.token, self.phone_id, self.verify = token, phone_id, verify_token
        self.allowed, self.log, self.client = {str(a) for a in allowed}, Path(dropped_log), client

    def mount(self, app: FastAPI, store: Store):
        @app.get("/webhooks/whatsapp")
        async def verify(request: Request):
            q = request.query_params
            if q.get("hub.mode") == "subscribe" and q.get("hub.verify_token") == self.verify:
                return PlainTextResponse(q.get("hub.challenge", ""))
            raise HTTPException(403)

        @app.post("/webhooks/whatsapp")
        async def incoming(request: Request):
            data = await request.json()
            for entry in data.get("entry", []):
                for ch in entry.get("changes", []):
                    for m in ch.get("value", {}).get("messages", []):
                        if m.get("type") != "text":
                            continue
                        if m["from"] not in self.allowed:
                            await aio.run_blocking(_drop, self.log, f"whatsapp:{m['from']}")
                            continue
                        await store.a.create_task("whatsapp", m["from"], m["text"]["body"])
            return {"ok": True}

    @aio.dual
    async def send(self, to, text):
        await http_call(self.client, "POST", f"https://graph.facebook.com/v20.0/{self.phone_id}/messages",
                        headers={"Authorization": f"Bearer {self.token}"},
                        json={"messaging_product": "whatsapp", "to": str(to), "type": "text", "text": {"body": text}})


class EmailAdapter:
    """fetch() -> [(from, subject, body)] of unseen mail; smtp_send(to, subject, body). Transports injected."""

    def __init__(self, fetch, smtp_send, allowed, dropped_log):
        self.fetch, self.smtp_send = fetch, smtp_send
        self.allowed, self.log = {a.lower() for a in allowed}, Path(dropped_log)

    @aio.dual
    async def poll(self, store: Store) -> int:
        """Inbound mail -> tasks. `fetch` may be sync (blocking IMAP: runs on the blocking pool) or async."""
        if inspect.iscoroutinefunction(self.fetch):
            rows = await self.fetch()
        else:
            rows = await aio.run_blocking(self.fetch)
            if inspect.isawaitable(rows):
                rows = await rows
        n = 0
        for sender, subject, body in rows:
            if sender.lower() not in self.allowed:
                await aio.run_blocking(_drop, self.log, f"email:{sender}")
                continue
            await store.a.create_task("email", sender, f"{subject}\n\n{body}")
            n += 1
        return n

    @aio.dual
    async def send(self, to, text):
        if inspect.iscoroutinefunction(self.smtp_send):
            await self.smtp_send(to, "Kai task result", text)
        else:
            r = await aio.run_blocking(self.smtp_send, to, "Kai task result", text)
            if inspect.isawaitable(r):
                await r


def ingest_docs(root, store: Store, llm) -> list[str]:
    """Turn files in inbox/docs into DRAFT skills (approval required). Injection-flagged docs are quarantined."""
    root = Path(root)
    inbox = state_dir(root) / "inbox"
    src = inbox / "docs"
    made = []
    for f in sorted(src.glob("*")) if src.exists() else []:
        if not f.is_file():
            continue
        text = f.read_text(encoding="utf-8", errors="ignore")
        if scan_injection(text):
            dest = inbox / "quarantine"
            dest.mkdir(parents=True, exist_ok=True)
            shutil.move(str(f), dest / f.name)
            continue
        try:
            d = json.loads(llm("ingest", text[:8000]))
            name = d["name"]
        except (ValueError, KeyError, TypeError):
            continue
        if not re.fullmatch(r"[A-Za-z0-9_\-]+", name) or scan_injection(d.get("body", "")):
            continue
        sd = skills_dir(root) / name
        if not sd.exists():
            sd.mkdir(parents=True)
            (sd / "SKILL.md").write_text(
                f"---\nname: {name}\ndescription: {d['description']}\n---\n{d['body']}", encoding="utf-8")
            (sd / "meta.json").write_text(json.dumps(
                {"version": 1, "status": "draft", "uses": 0, "success_rate": 0.0, "source": f"doc:{f.name}"}),
                encoding="utf-8")
            with store.conn:
                store.conn.execute("insert into approval(kind,ref,status) values('skill',?, 'pending')", (name,))
            made.append(name)
        done = inbox / "processed"
        done.mkdir(parents=True, exist_ok=True)
        shutil.move(str(f), done / f.name)
    return made

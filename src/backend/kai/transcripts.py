"""Transcripts (DB-P2): meeting audio (via `stt.Transcriber`) or pasted text goes through `observe()`, and H1 (Claude) pulls out
action items. Those become PROPOSED idea cards (category "action") the user can act on - nothing is turned into a task or a
goal automatically. Sensitive text is neither stored nor sent to Claude."""
import datetime
import hashlib
import json
import re

from fastapi import APIRouter, File, Form, UploadFile
from pydantic import BaseModel

from .errors import Validation
from .memory import _SENSITIVE
from .xcall import xcall


class TranscriptIn(BaseModel):
    title: str = "Transcript"
    text: str
    day: str | None = None


MAX_ACTIONS = 8
MAX_CHARS = 12000


def _parse_actions(raw) -> list[dict]:
    m = re.search(r"\{.*\}", raw or "", re.S)
    try:
        d = json.loads(m.group(0)) if m else None
    except ValueError:
        return []
    items = d.get("actions") if isinstance(d, dict) else None
    out = [{"title": str(a["title"]).strip()[:140], "owner": str(a.get("owner") or "").strip()[:60], "due": str(a.get("due") or "").strip()[:40]}
           for a in (items if isinstance(items, list) else []) if isinstance(a, dict) and str(a.get("title", "")).strip()]
    return out[:MAX_ACTIONS]


class Transcripts:
    def __init__(self, observer, cards, ask, transcriber=None):
        """`ask(kind, prompt) -> str` is H1 (sync or async)."""
        self.observer, self.cards, self.ask, self.transcriber = observer, cards, ask, transcriber

    async def import_text(self, title: str, text: str, day: str | None = None) -> dict:
        text = (text or "").strip()
        if not text:
            raise Validation("The transcript is empty.")
        ref = hashlib.sha1(text.encode()).hexdigest()[:16]
        obs = await self.observer.observe("transcript", "transcript", text, {"ref": ref, "title": title or "Transcript"})
        out = {"status": obs["status"], "proposals": [], "ref": ref}
        if obs["status"] != "observed" or _SENSITIVE.search(text):
            return out
        try:
            raw = await xcall(self.ask, "transcript_actions",
                              "List the concrete action items someone agreed to in this meeting transcript as JSON "
                              '{"actions": [{"title": "...", "owner": "...", "due": "..."}]}. Only real commitments.\n\n' + text[:MAX_CHARS])
        except Exception:  # noqa: BLE001 - the transcript is already remembered; proposals are the bonus
            return out
        day = day or datetime.date.today().isoformat()
        for i, a in enumerate(_parse_actions(raw), 1):
            body = (f"Owner: {a['owner'] or 'unassigned'}" + (f" - due {a['due']}" if a["due"] else "") +
                    f"\nProposed from the transcript \"{title or 'Transcript'}\". Nothing was created - add it as a task or goal if you want it.")
            self.cards.upsert(uid=f"transcript:{ref}:{i}", day=day, kind="idea", category="action", title=f"Action: {a['title']}", body=body)
            out["proposals"].append(a)
        return out

    async def import_audio(self, name: str, data: bytes, day: str | None = None, language: str | None = None) -> dict:
        if self.transcriber is None:
            raise Validation("Speech-to-text is not available.", "Install the speech model in Settings > Voice.")
        suffix = "." + name.rsplit(".", 1)[-1] if "." in name else ".webm"
        t = await xcall(self.transcriber.transcribe, data, suffix, language)
        return {**await self.import_text(name.rsplit(".", 1)[0], t["text"], day), "duration": t.get("duration"), "language": t.get("language")}


def make_transcripts_api(tr: Transcripts, audit):
    r = APIRouter()

    @r.post("/api/transcripts")
    async def import_text(b: TranscriptIn):
        out = await tr.import_text(b.title, b.text, b.day)
        audit.record("user", "transcript.import", out["ref"], meta={"status": out["status"], "proposals": len(out["proposals"])})
        return out

    @r.post("/api/transcripts/audio")
    async def import_audio(audio: UploadFile = File(...), language: str | None = Form(None)):
        out = await tr.import_audio(audio.filename or "meeting.webm", await audio.read(), language=language)
        audit.record("user", "transcript.import", out["ref"], meta={"status": out["status"], "proposals": len(out["proposals"]), "audio": True})
        return out

    return r

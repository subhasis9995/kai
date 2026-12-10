"""Speech-to-text (A-V1): faster-whisper on CPU (keeps the 6 GB GPU free for the LLM), English + Bengali.

The model is downloaded only when the user asks (Settings / mic button prompt) into models/whisper."""
import gc
import logging
import os
import tempfile
import threading
import time
from pathlib import Path

from fastapi import APIRouter, File, Form, Response, UploadFile
from pydantic import BaseModel

from . import aio
from .errors import AppError, BadOutput, Validation
from .study import speech

log = logging.getLogger("kai.stt")
ALLOWED = ("en", "bn")
MAX_BYTES = 25 * 1024 * 1024
SIZES = {"tiny": 75, "base": 145, "small": 470, "medium": 1500}  # approx MB


def _default_installed(size, root):
    d = Path(root) / f"models--Systran--faster-whisper-{size}" / "snapshots"
    return d.exists() and any((s / "model.bin").exists() for s in d.iterdir())


def _default_loader(size, root, device, compute):
    """local_files_only when already installed: without it huggingface_hub does network checks that took ~170 s here."""
    from faster_whisper import WhisperModel  # noqa: PLC0415 - optional/heavy; only loaded when transcription is used
    return WhisperModel(size, device=device, compute_type=compute, download_root=str(root),
                        local_files_only=_default_installed(size, root))


class Transcriber:
    def __init__(self, root, size="small", device="cpu", compute="int8", loader=_default_loader, installed=_default_installed):
        self.root, self.size, self.device, self.compute = Path(root), size, device, compute
        self._loader, self._installed = loader, installed
        self._model, self._lock, self._load_lock = None, threading.Lock(), threading.Lock()
        self._downloading, self._error, self.last_used = False, None, 0.0
        self._sup = aio.TaskSupervisor("stt")

    @aio.dual
    async def preload(self) -> None:
        """Load the model in a supervised background task so the first mic press is instant (no-op if missing / loaded).
        Returns immediately; the load runs off the event loop."""
        async def go():
            try:
                await aio.run_blocking(self._ensure)
                self.last_used = time.monotonic()
            except Exception:  # noqa: BLE001 - not installed yet / load failure: surfaces on first use
                log.debug("preload skipped", exc_info=True)
        self._sup.spawn(go(), "whisper-preload")

    async def aclose(self) -> None:
        """Cancel background loads/downloads (shutdown)."""
        await self._sup.cancel_all()

    def unload_if_idle(self, minutes=10, clock=time.monotonic) -> bool:
        """Free the speech model from RAM when it has not been used for `minutes` (reloaded on next use)."""
        with self._lock:
            if self._model is None or clock() - self.last_used < minutes * 60:
                return False
            self._model = None
        gc.collect()
        log.info("speech model unloaded (idle)")
        return True

    # ------------------------------------------------------------------ status
    def status(self) -> dict:
        return {"model": self.size, "installed": self._installed(self.size, self.root), "downloading": self._downloading,
                "loaded": self._model is not None, "error": self._error, "approx_mb": SIZES.get(self.size),
                "sizes": SIZES, "languages": list(ALLOWED)}

    def set_size(self, size):
        if size not in SIZES:
            raise Validation("Unknown model size.", "Choose one of: " + ", ".join(SIZES))
        with self._lock:
            self.size, self._model = size, None

    @aio.dual
    async def download(self, size=None) -> bool:
        """Start a background download of the model (user-initiated). False if one is already running.
        Returns as soon as the supervised task is started; progress/errors are reported through `status()`."""
        if size:
            self.set_size(size)
        with self._lock:
            if self._downloading:
                return False
            self._downloading, self._error = True, None

        def load():
            self.root.mkdir(parents=True, exist_ok=True)
            m = self._loader(self.size, self.root, self.device, self.compute)
            with self._lock:
                self._model = m
                self.last_used = time.monotonic()

        async def go():
            try:
                await aio.run_blocking(load)
            except Exception as e:  # noqa: BLE001 - network / disk: report via status
                log.exception("whisper download failed")
                self._error = str(e)[:160]
            finally:
                self._downloading = False
        self._sup.spawn(go(), "whisper-download")
        return True

    # -------------------------------------------------------------- transcribe
    def _ensure(self):
        """Blocking (worker thread only). `_lock` is held only briefly so the event loop never waits on a model load;
        `_load_lock` serialises loads so two callers never load the model twice."""
        with self._load_lock:
            with self._lock:
                if self._model is not None:
                    return self._model
                size = self.size
            if not self._installed(size, self.root):
                raise Validation("The speech model is not installed yet.",
                                 f"Download the '{size}' model (~{SIZES.get(size, '?')} MB) from Settings > Voice.")
            m = self._loader(size, self.root, self.device, self.compute)
            with self._lock:
                self._model = m
            return m

    @aio.dual
    async def transcribe(self, data: bytes, suffix=".webm", language=None) -> dict:
        """Validate, then decode off the event loop (model load + inference + temp file are blocking)."""
        if not data:
            raise Validation("No audio received.")
        if len(data) > MAX_BYTES:
            raise Validation("Audio is too large (max 25 MB).")
        return await aio.run_blocking(self._transcribe_sync, data, suffix, language)

    def _transcribe_sync(self, data: bytes, suffix, language) -> dict:
        model = self._ensure()
        self.last_used = time.monotonic()
        fd, path = tempfile.mkstemp(suffix=suffix)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            t0 = time.monotonic()
            try:
                segs, info = model.transcribe(path, language=language, vad_filter=True, beam_size=1)
                text = "".join(s.text for s in segs).strip()
                if not text:
                    segs, info = model.transcribe(path, language=language, vad_filter=False, beam_size=1)
                    text = "".join(s.text for s in segs).strip()
                lang = info.language
                if language is None and lang not in ALLOWED:  # e.g. Hindi mis-detect: this app supports en/bn only
                    segs, info = model.transcribe(path, language="en", vad_filter=False, beam_size=1)
                    text, lang = "".join(s.text for s in segs).strip(), "en"
            except AppError:
                raise
            except Exception as e:  # noqa: BLE001 - undecodable audio etc.
                raise BadOutput("Could not read that audio.", "Try recording again.", cause=e) from e
            if not text:
                raise BadOutput("I could not hear any speech.", "Speak closer to the microphone and try again.")
            log.info("stt ok %.1fs audio in %.1fs", info.duration, time.monotonic() - t0)
            return {"text": text, "language": lang, "duration": round(float(info.duration), 2)}
        finally:
            try:
                os.remove(path)
            except OSError:
                pass


def make_voice_api(transcriber, audit, store=None):
    class Download(BaseModel):
        size: str | None = None

    r = APIRouter()

    @r.get("/api/voice/status")
    async def status():
        return await aio.run_blocking(transcriber.status)      # checks the model folder on disk

    @r.post("/api/voice/download", status_code=202)
    async def download(body: Download):
        started = await transcriber.download(body.size)
        if store is not None and body.size:
            await aio.run_blocking(store.set_setting, "voice.size", transcriber.size)   # the chosen size survives a restart
        audit.record("user", "voice.download", transcriber.size, meta={"started": started})
        return {"started": started, **await aio.run_blocking(transcriber.status)}

    class Speak(BaseModel):
        text: str
        voice: str = "en-IN-NeerjaNeural"
        rate: float = 1.0

    @r.get("/api/voice/tts/voices")
    async def tts_voices():
        """Natural voices (women and men, English and Bengali) plus whether the engine can run here. Computer voices are listed by the browser."""
        return {"available": await aio.run_blocking(speech.available), "online": True, "voices": speech.CATALOG}

    @r.post("/api/voice/tts/audio")
    async def tts_audio(body: Speak):
        """One short piece of speech as audio (for chat read-aloud and the voice preview)."""
        audio = await speech.synthesize(body.text, body.voice, body.rate)
        audit.record("user", "voice.tts", body.voice, meta={"chars": len(body.text)})
        return Response(audio, media_type="audio/mpeg", headers={"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"})

    @r.post("/api/voice/stt")
    async def stt(audio: UploadFile = File(...), language: str | None = Form(None)):
        data = await audio.read()
        suffix = Path(audio.filename or "v.webm").suffix or ".webm"
        t0 = time.monotonic()
        try:
            out = await transcriber.transcribe(data, suffix, language if language in ALLOWED else None)
        except AppError as e:
            audit.record("user", "voice.stt", "mic", "fail", e.code, (time.monotonic() - t0) * 1000, {"bytes": len(data)})
            raise
        audit.record("user", "voice.stt", "mic", "ok", None, (time.monotonic() - t0) * 1000,
                     {"bytes": len(data), "chars": len(out["text"]), "lang": out["language"]})
        return out

    return r

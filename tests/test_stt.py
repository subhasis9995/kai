import asyncio
import io
import threading
import types

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kai.audit import Audit
from kai.errors import BadOutput, Validation, install_handlers
from kai.store import Store
from kai.stt import Transcriber, make_voice_api


class Seg:
    def __init__(self, text):
        self.text = text


class FakeModel:
    def __init__(self, lang="en", text=" hello world ", prob=0.9):
        self.lang, self.text, self.prob, self.calls = lang, text, prob, []

    def transcribe(self, path, **kw):
        self.calls.append(kw)
        lang = kw.get("language") or self.lang
        return iter([Seg(self.text)]), types.SimpleNamespace(language=lang, language_probability=self.prob, duration=2.5)


def mk(tmp_path, model=None, loads=None):
    loads = loads if loads is not None else []

    def loader(size, root, device, compute):
        loads.append(size)
        return model or FakeModel()

    t = Transcriber(tmp_path / "whisper", loader=loader, installed=lambda size, root: True)
    return t, loads


async def test_transcribe_returns_text_language_duration(tmp_path):
    t, _ = mk(tmp_path)
    r = await t.transcribe(b"RIFFxxxx", suffix=".webm")
    assert r == {"text": "hello world", "language": "en", "duration": 2.5}


async def test_model_loaded_once_lazily(tmp_path):
    t, loads = mk(tmp_path)
    assert loads == []
    await t.transcribe(b"a")
    await t.transcribe(b"b")
    assert loads == ["small"]


async def test_bengali_detected_and_passed_through(tmp_path):
    t, _ = mk(tmp_path, FakeModel(lang="bn", text=" আজ কেমন আছো "))
    r = await t.transcribe(b"a")
    assert r["language"] == "bn" and r["text"] == "আজ কেমন আছো"


async def test_unsupported_language_is_retried_as_english(tmp_path):
    m = FakeModel(lang="hi", text="namaste")
    t, _ = mk(tmp_path, m)
    r = await t.transcribe(b"a")
    assert r["language"] == "en" and len(m.calls) == 2 and m.calls[1]["language"] == "en"


async def test_language_hint_limits_detection(tmp_path):
    m = FakeModel()
    t, _ = mk(tmp_path, m)
    await t.transcribe(b"a", language="bn")
    assert m.calls[0]["language"] == "bn"


async def test_empty_result_is_typed_error(tmp_path):
    t, _ = mk(tmp_path, FakeModel(text="   "))
    with pytest.raises(BadOutput):
        await t.transcribe(b"a")


async def test_size_and_empty_audio_validation(tmp_path):
    t, _ = mk(tmp_path)
    with pytest.raises(Validation):
        await t.transcribe(b"")
    with pytest.raises(Validation):
        await t.transcribe(b"x" * (26 * 1024 * 1024))


async def test_missing_model_gives_actionable_error(tmp_path):
    t = Transcriber(tmp_path / "w", loader=lambda *a: FakeModel(), installed=lambda size, root: False)
    with pytest.raises(Validation) as e:
        await t.transcribe(b"abc")
    assert "download" in e.value.hint.lower()
    assert t.status()["installed"] is False


async def test_decode_failure_is_bad_output(tmp_path):
    class Bad:
        def transcribe(self, path, **kw):
            raise RuntimeError("av decode error")

    t, _ = mk(tmp_path, Bad())
    with pytest.raises(BadOutput):
        await t.transcribe(b"garbage")


async def test_download_runs_in_background_and_reports_status(tmp_path):
    done = threading.Event()

    def loader(size, root, device, compute):
        done.wait(2)
        return FakeModel()

    state = {"inst": False}
    t = Transcriber(tmp_path / "w", loader=loader, installed=lambda size, root: state["inst"])
    assert await t.download("tiny") is True
    assert t.status()["downloading"] is True
    assert await t.download("tiny") is False  # already running
    state["inst"] = True
    done.set()
    for _ in range(50):
        if not t.status()["downloading"]:
            break
        await asyncio.sleep(0.02)
    assert t.status()["downloading"] is False and t.status()["model"] == "tiny"


def test_api_stt_and_status_and_audit(tmp_path):
    st = Store(tmp_path / "d.db")
    t, _ = mk(tmp_path)
    app = FastAPI()
    install_handlers(app)
    app.include_router(make_voice_api(t, Audit(st)))
    c = TestClient(app)
    assert c.get("/api/voice/status").json()["installed"] is True
    r = c.post("/api/voice/stt", files={"audio": ("v.webm", io.BytesIO(b"1234"), "audio/webm")})
    assert r.status_code == 200 and r.json()["text"] == "hello world"
    a = Audit(st).query(action="voice.stt")[0]
    assert a["outcome"] == "ok" and "hello" not in str(a)
    bad = c.post("/api/voice/stt", files={"audio": ("v.webm", io.BytesIO(b""), "audio/webm")})
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "VALIDATION"


def test_default_loader_stays_offline_when_model_is_installed(tmp_path, monkeypatch):
    import sys

    import kai.stt as stt
    seen = {}

    class FakeWM:
        def __init__(self, size, **kw):
            seen.update(kw)

    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=FakeWM))
    snap = tmp_path / "models--Systran--faster-whisper-small" / "snapshots" / "abc"
    snap.mkdir(parents=True)
    (snap / "model.bin").write_bytes(b"x")
    stt._default_loader("small", tmp_path, "cpu", "int8")
    assert seen["local_files_only"] is True  # no network round-trips (they took ~170 s)
    stt._default_loader("tiny", tmp_path, "cpu", "int8")
    assert seen["local_files_only"] is False  # not installed: allow the download


async def test_preload_loads_in_background_and_ignores_missing(tmp_path):
    t = Transcriber(tmp_path / "w", loader=lambda *a: FakeModel(), installed=lambda size, root: True)
    await t.preload()
    for _ in range(100):
        if t.status()["loaded"]:
            break
        await asyncio.sleep(0.02)
    assert t.status()["loaded"]
    t2 = Transcriber(tmp_path / "w2", loader=lambda *a: FakeModel(), installed=lambda size, root: False)
    await t2.preload()
    await asyncio.sleep(0.2)
    assert not t2.status()["loaded"]


async def test_transcribe_runs_off_the_event_loop(tmp_path):
    seen = []

    class M(FakeModel):
        def transcribe(self, path, **kw):
            seen.append(threading.current_thread() is threading.main_thread())
            return super().transcribe(path, **kw)
    t, _ = mk(tmp_path, M())
    await t.transcribe(b"a")
    assert seen == [False]


async def test_event_loop_stays_responsive_during_a_slow_model_load(tmp_path):
    gate = threading.Event()

    def loader(size, root, device, compute):
        gate.wait(5)
        return FakeModel()
    t = Transcriber(tmp_path / "w", loader=loader, installed=lambda size, root: True)
    task = asyncio.create_task(t.transcribe(b"a"))
    ticks = 0
    for _ in range(5):
        await asyncio.sleep(0.01)
        ticks += 1
        t.status()                                   # takes only the brief lock, never the load lock
    gate.set()
    assert ticks == 5 and (await task)["text"] == "hello world"


async def test_concurrent_transcribes_load_the_model_once(tmp_path):
    t, loads = mk(tmp_path)
    await asyncio.gather(*[t.transcribe(b"a") for _ in range(4)])
    assert loads == ["small"]


async def test_download_failure_is_reported_through_status(tmp_path):
    def loader(size, root, device, compute):
        raise OSError("disk full")
    t = Transcriber(tmp_path / "w", loader=loader, installed=lambda size, root: False)
    assert await t.download("tiny") is True
    for _ in range(100):
        if not t.status()["downloading"]:
            break
        await asyncio.sleep(0.02)
    assert "disk full" in (t.status()["error"] or "")


async def test_aclose_cancels_background_tasks(tmp_path):
    gate = threading.Event()

    def loader(size, root, device, compute):
        gate.wait(5)
        return FakeModel()
    t = Transcriber(tmp_path / "w", loader=loader, installed=lambda size, root: False)
    await t.download("tiny")
    await t.aclose()
    gate.set()
    assert t._sup.running == []


def test_legacy_sync_transcribe_works_through_dual(tmp_path):
    t, _ = mk(tmp_path)
    assert t.transcribe(b"a")["text"] == "hello world"


def test_tts_catalog_has_women_and_men_in_both_languages_and_audio_validates(tmp_path, monkeypatch):
    from kai.study import speech
    st = Store(tmp_path / "d.db")
    t, _ = mk(tmp_path)
    app = FastAPI()
    install_handlers(app)
    app.include_router(make_voice_api(t, Audit(st), st))
    c = TestClient(app)
    body = c.get("/api/voice/tts/voices").json()
    kinds = {(v["lang"], v["gender"]) for v in body["voices"]}
    assert kinds == {("en", "female"), ("en", "male"), ("bn", "female"), ("bn", "male")}

    async def fake(text, voice, rate):
        assert voice in speech.CATALOG_IDS
        return b"mp3"
    monkeypatch.setattr(speech, "synthesize", fake)
    r = c.post("/api/voice/tts/audio", json={"text": "hi", "voice": "en-US-AriaNeural"})
    assert r.status_code == 200 and r.content == b"mp3"
    monkeypatch.undo()
    bad = c.post("/api/voice/tts/audio", json={"text": "hi", "voice": "not-a-voice"})
    assert bad.status_code == 400
    # choosing a size is remembered across restarts
    c.post("/api/voice/download", json={"size": "tiny"})
    assert st.get_setting("voice.size") == "tiny"

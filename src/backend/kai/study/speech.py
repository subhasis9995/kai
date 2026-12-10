"""Natural Indian-English voice for the read-aloud instructor, through Microsoft's online speech service (the `edge-tts` package).

Optional: when the package is missing or the machine is offline the caller gets a plain `ProviderDown` and the reader falls back to the
voices installed in the browser. The text sent is the lesson narration only. Small in-memory cache so replaying a page costs nothing."""

import asyncio
import hashlib
from collections import OrderedDict

from ..errors import ProviderDown, Validation

VOICES = {"female": "en-IN-NeerjaNeural", "male": "en-IN-PrabhatNeural"}
# The voice catalog for Settings > Voice (and chat read-aloud): natural neural voices, English and Bengali, women and men.
# `id` is the service's voice name; `gender` lets a Bengali reply keep the same gender as the voice picked for English.
CATALOG = [
    {"id": "en-IN-NeerjaNeural", "label": "Neerja", "lang": "en", "locale": "en-IN", "gender": "female", "note": "Indian English, warm"},
    {"id": "en-US-AriaNeural", "label": "Aria", "lang": "en", "locale": "en-US", "gender": "female", "note": "US English, expressive"},
    {"id": "en-US-JennyNeural", "label": "Jenny", "lang": "en", "locale": "en-US", "gender": "female", "note": "US English, friendly"},
    {"id": "en-GB-SoniaNeural", "label": "Sonia", "lang": "en", "locale": "en-GB", "gender": "female", "note": "British English"},
    {"id": "en-IN-PrabhatNeural", "label": "Prabhat", "lang": "en", "locale": "en-IN", "gender": "male", "note": "Indian English"},
    {"id": "en-US-GuyNeural", "label": "Guy", "lang": "en", "locale": "en-US", "gender": "male", "note": "US English"},
    {"id": "en-GB-RyanNeural", "label": "Ryan", "lang": "en", "locale": "en-GB", "gender": "male", "note": "British English"},
    {"id": "bn-IN-TanishaaNeural", "label": "Tanishaa", "lang": "bn", "locale": "bn-IN", "gender": "female", "note": "Bengali (India)"},
    {"id": "bn-BD-NabanitaNeural", "label": "Nabanita", "lang": "bn", "locale": "bn-BD", "gender": "female", "note": "Bengali (Bangladesh)"},
    {"id": "bn-IN-BashkarNeural", "label": "Bashkar", "lang": "bn", "locale": "bn-IN", "gender": "male", "note": "Bengali (India)"},
    {"id": "bn-BD-PradeepNeural", "label": "Pradeep", "lang": "bn", "locale": "bn-BD", "gender": "male", "note": "Bengali (Bangladesh)"},
]
CATALOG_IDS = {v["id"] for v in CATALOG}
MAX_CHARS = 1500
_cache: OrderedDict[str, bytes] = OrderedDict()
_CACHE_MAX = 48


def available() -> bool:
    try:
        import edge_tts  # noqa: F401, PLC0415 - optional dependency, probed on demand
    except ImportError:
        return False
    return True


def rate_string(rate: float) -> str:
    """0.5..1.6 times normal speed -> the "+10%" form the service wants."""
    pct = round((max(0.5, min(1.6, float(rate))) - 1.0) * 100)
    return f"{pct:+d}%"


async def synthesize(text: str, voice: str = "female", rate: float = 1.0) -> bytes:
    text = " ".join(str(text or "").split())
    if not text:
        raise Validation("There is nothing to read.")
    if len(text) > MAX_CHARS:
        raise Validation(f"Read at most {MAX_CHARS} characters at a time.")
    name = VOICES.get(voice) or (voice if voice in CATALOG_IDS else None)
    if name is None:
        raise Validation("Unknown voice.", "Pick one from Settings > Voice.")
    key = hashlib.sha256(f"{name}|{rate_string(rate)}|{text}".encode()).hexdigest()
    if key in _cache:
        _cache.move_to_end(key)
        return _cache[key]
    try:
        import edge_tts  # noqa: PLC0415 - optional dependency
    except ImportError as e:
        raise ProviderDown(
            "The natural voice is not installed on this computer.", "Install the edge-tts package, or use this computer's own voice.", cause=e
        ) from e

    async def run() -> bytes:
        out = bytearray()
        async for ch in edge_tts.Communicate(text, name, rate=rate_string(rate)).stream():
            if ch.get("type") == "audio":
                out += ch["data"]
        return bytes(out)

    try:
        audio = await asyncio.wait_for(run(), timeout=30)
    except Exception as e:  # noqa: BLE001 - offline, blocked, service change: all mean "use the local voice"
        raise ProviderDown("The natural voice could not be reached.", "Check your internet connection, or use this computer's own voice.", cause=e) from e
    if not audio:
        raise ProviderDown("The natural voice returned no sound.", "Use this computer's own voice.")
    _cache[key] = audio
    while len(_cache) > _CACHE_MAX:
        _cache.popitem(last=False)
    return audio

import pytest

from kai import probes
from kai.config import load_config

pytestmark = pytest.mark.live
cfg = load_config()

def test_live_claude(): assert probes.probe_claude(cfg).status == "ok"
def test_live_gemini(): assert probes.probe_gemini(cfg).status == "ok"
def test_live_ollama(): assert probes.probe_ollama(cfg).status == "ok"
def test_live_google(): assert probes.probe_google(cfg).status in ("ok", "skip")

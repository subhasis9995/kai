from unittest.mock import MagicMock

import httpx

from kai.grounding_google import GoogleGrounding


async def test_google_grounding_unavailable_without_key(monkeypatch):
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    gg = GoogleGrounding(api_key=None)
    assert not gg.is_available()
    res = await gg.search("latest AI news")
    assert not res.available
    assert res.error == "NO_API_KEY"
    assert res.sources == []


async def test_google_grounding_gemini_extracts_sources_and_text():
    mock_client = MagicMock()
    mock_candidate = MagicMock()
    mock_candidate.content.parts = [MagicMock(text="Quantum computing reached 1000 qubits in 2026.")]
    
    # Grounding metadata
    mock_chunk1 = MagicMock()
    mock_chunk1.web.uri = "https://nature.com/articles/quantum-2026"
    mock_chunk1.web.title = "Quantum Breakthrough 2026"
    
    mock_chunk2 = MagicMock()
    mock_chunk2.web.uri = "https://techcrunch.com/quantum-scale"
    mock_chunk2.web.title = "TechCrunch: 1000 Qubits Achieved"
    
    mock_candidate.grounding_metadata.grounding_chunks = [mock_chunk1, mock_chunk2]
    mock_candidate.grounding_metadata.web_search_queries = ["quantum computing qubits 2026"]
    
    mock_response = MagicMock()
    mock_response.candidates = [mock_candidate]
    mock_response.text = "Quantum computing reached 1000 qubits in 2026."
    mock_client.models.generate_content.return_value = mock_response

    gg = GoogleGrounding(api_key="test-key", client=mock_client)
    assert gg.is_available()
    res = await gg.search("quantum computing 2026")
    
    assert res.available
    assert "1000 qubits" in res.text
    assert len(res.sources) == 2
    assert res.sources[0]["url"] == "https://nature.com/articles/quantum-2026"
    assert res.sources[0]["title"] == "Quantum Breakthrough 2026"
    assert res.sources[1]["url"] == "https://techcrunch.com/quantum-scale"
    assert res.queries == ["quantum computing qubits 2026"]
    assert res.engine == "google"


async def test_google_grounding_custom_search_rest_fallback():
    mock_cse_response = {
        "items": [
            {
                "title": "Python 3.14 Released",
                "link": "https://python.org/news/3.14",
                "snippet": "Python 3.14 is officially released with zero GIL."
            },
            {
                "title": "What is new in Python 3.14",
                "link": "https://realpython.com/python-314",
                "snippet": "A deep dive into Python 3.14 features."
            }
        ]
    }
    
    c = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json=mock_cse_response)))
    gg = GoogleGrounding(api_key="test-key", cse_id="test-cx", http_client=c)
    assert gg.is_available()
    
    res = await gg.search_custom_search("python 3.14 news")
    assert res.available
    assert len(res.sources) == 2
    assert res.sources[0]["url"] == "https://python.org/news/3.14"
    assert res.sources[0]["title"] == "Python 3.14 Released"
    assert "zero GIL" in res.sources[0]["snippet"]


async def test_google_grounding_handles_api_exception():
    mock_client = MagicMock()
    mock_client.models.generate_content.side_effect = RuntimeError("Quota exceeded 429")

    gg = GoogleGrounding(api_key="test-key", client=mock_client)
    res = await gg.search("some query")
    assert not res.available
    assert "Quota exceeded" in res.error
    assert res.sources == []


async def test_gemini_call_times_out_to_unavailable():
    import threading
    gate = threading.Event()

    class Slow:
        class models:
            @staticmethod
            def generate_content(**kw):
                gate.wait(2)
    gg = GoogleGrounding(api_key="k", client=Slow())
    res = await gg.search("q", timeout=0.1)
    gate.set()
    assert res.available is False


async def test_custom_search_http_error_is_unavailable():
    c = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(500)))
    gg = GoogleGrounding(api_key="k", cse_id="cx", http_client=c)
    res = await gg.search_custom_search("q")
    assert res.available is False and res.engine == "google_custom_search"

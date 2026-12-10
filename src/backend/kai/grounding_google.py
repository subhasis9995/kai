"""Google Search Grounding module (Phase 1 / P30-01).

Supports:
1. Gemini Grounding with Google Search (via google.genai / ADK tools).
2. Google Custom Search JSON API fallback (via GOOGLE_CSE_ID).
Gracefully reports unavailable when no key is configured, enabling dual-stream fallback.
"""
import asyncio
import logging
import os
from dataclasses import dataclass, field

from . import aio, net

log = logging.getLogger("kai.grounding.google")


@dataclass
class GroundingResult:
    available: bool
    text: str = ""
    sources: list[dict] = field(default_factory=list)  # [{"title": str, "url": str, "snippet": str}]
    queries: list[str] = field(default_factory=list)
    engine: str = "google"
    error: str | None = None


class GoogleGrounding:
    def __init__(self, api_key: str | None = None, cse_id: str | None = None,
                 model: str = "gemini-2.0-flash", client=None, http_client=None):
        self.api_key = api_key or os.environ.get("GOOGLE_API_KEY")
        self.cse_id = cse_id or os.environ.get("GOOGLE_CSE_ID")
        self.model = model
        self.client = client
        self.http_client = http_client

    def is_available(self) -> bool:
        return bool(self.api_key and self.api_key.strip())

    @aio.dual
    async def search(self, query: str, timeout: float = 15.0) -> GroundingResult:  # noqa: ASYNC109 - explicit per-call deadline is part of the API
        """Search via Gemini with Google Search grounding. The (sync) genai SDK call runs on the blocking pool under
        `timeout`; failures come back as an unavailable GroundingResult, cancellation propagates."""
        if not self.is_available():
            return GroundingResult(available=False, error="NO_API_KEY")

        if self.cse_id and self.client is None:
            # If specifically configured with Custom Search ID and no genai client injected
            return await self.search_custom_search(query, timeout=timeout)

        try:
            async with asyncio.timeout(timeout):
                resp = await aio.run_blocking(self._generate, query)

            text = resp.text or ""
            sources = []
            queries = []

            for cand in getattr(resp, "candidates", []) or []:
                meta = getattr(cand, "grounding_metadata", None)
                if meta:
                    queries.extend(getattr(meta, "web_search_queries", []) or [])
                    chunks = getattr(meta, "grounding_chunks", []) or []
                    for chunk in chunks:
                        web = getattr(chunk, "web", None)
                        if web:
                            uri = getattr(web, "uri", "") or ""
                            title = getattr(web, "title", "") or ""
                            if uri:
                                sources.append({"title": title or uri, "url": uri, "snippet": ""})

            return GroundingResult(
                available=True,
                text=text,
                sources=sources,
                queries=list(dict.fromkeys(queries)),
                engine="google",
            )
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.warning("Google grounding failed for query '%s': %s", query, e)
            return GroundingResult(available=False, error=str(e), engine="google")

    def _generate(self, query: str):
        """Blocking Gemini call (sync SDK): only ever run via aio.run_blocking."""
        client = self.client
        if client is None:
            from google import genai  # noqa: PLC0415 - optional/heavy; only the Gemini grounding path needs it
            client = genai.Client(api_key=self.api_key)

        from google.genai import types  # noqa: PLC0415 - optional/heavy
        config = types.GenerateContentConfig(
            tools=[types.Tool(google_search=types.GoogleSearch())],
            temperature=0.2,
        )
        prompt = f"Search Google and answer factually with verified details: {query}"
        return client.models.generate_content(model=self.model, contents=prompt, config=config)

    @aio.dual
    async def search_custom_search(self, query: str, timeout: float = 10.0) -> GroundingResult:  # noqa: ASYNC109 - explicit per-call deadline is part of the API
        """Search via Google Custom Search REST API."""
        if not self.is_available() or not self.cse_id:
            return GroundingResult(available=False, error="NO_API_KEY_OR_CSE_ID")

        url = "https://www.googleapis.com/customsearch/v1"
        params = {"key": self.api_key, "cx": self.cse_id, "q": query, "num": 5}
        try:
            client = self.http_client or net.client()
            resp = await client.get(url, params=params, timeout=timeout)
            resp.raise_for_status()
            data = resp.json()
            items = data.get("items", []) or []
            sources = [
                {
                    "title": item.get("title", ""),
                    "url": item.get("link", ""),
                    "snippet": item.get("snippet", ""),
                }
                for item in items if item.get("link")
            ]
            text = "\n\n".join(f"{s['title']}: {s['snippet']}" for s in sources)
            return GroundingResult(
                available=True,
                text=text,
                sources=sources,
                queries=[query],
                engine="google_custom_search",
            )
        except Exception as e:
            log.warning("Google Custom Search REST API failed: %s", e)
            return GroundingResult(available=False, error=str(e), engine="google_custom_search")

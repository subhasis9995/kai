"""Dual-Stream Sensory Grounding (Phase 1 / P30-02).

Performs parallel real-time web perception using:
1. DuckDuckGo (open web breadth, unauthenticated scraping)
2. Google Search Grounding (Gemini grounding / Custom Search)

Computes Cross-Corroboration score, performs source deduplication,
and enables 100% resilient failover across search providers.
"""
import inspect
import logging
from dataclasses import dataclass, field
from urllib.parse import urlparse

from . import aio
from .errors import ProviderDown, Result
from .grounding_google import GoogleGrounding, GroundingResult
from .search import search_result

log = logging.getLogger("kai.grounding.dual")


@dataclass
class DualGroundingResult:
    ok: bool
    tier: str  # "dual_verified" | "google" | "duckduckgo" | "none"
    corroboration_score: float = 0.0
    sources: list[dict] = field(default_factory=list)
    summary_text: str = ""
    queries: list[str] = field(default_factory=list)
    error: str | None = None


def _norm_url(u: str) -> str:
    """Normalize url for deduplication."""
    try:
        p = urlparse(u.strip().lower())
        netloc = p.netloc.replace("www.", "")
        path = p.path.rstrip("/")
        return f"{p.scheme}://{netloc}{path}"
    except Exception:
        return u.strip().lower()


class DualStreamGrounding:
    def __init__(self, google: GoogleGrounding | None = None, ddg_fn=None, max_workers: int = 2):
        self.google = google or GoogleGrounding()
        if ddg_fn is not None:
            self.ddg_fn = ddg_fn
        else:
            self.ddg_fn = lambda q, max_results=5, timeout=15.0: search_result(q, max_results)
        self.max_workers = max_workers

    @aio.dual
    async def search(self, query: str, timeout: float = 15.0) -> DualGroundingResult:  # noqa: ASYNC109 - explicit per-call deadline is part of the API
        """Run DuckDuckGo and Google Grounding concurrently. Each stream fails independently (isolated, logged);
        cancellation propagates to both."""
        ddg_res, google_res = await aio.gather_bounded(
            [self._run_ddg(query, timeout), self._run_google(query, timeout)], limit=max(2, self.max_workers))

        ddg_ok = ddg_res and ddg_res.ok and bool(ddg_res.value)
        google_ok = google_res and google_res.available and bool(google_res.sources or google_res.text)

        if not ddg_ok and not google_ok:
            err = (google_res.error if google_res else None) or (str(ddg_res.error) if ddg_res else "Both engines failed")
            return DualGroundingResult(ok=False, tier="none", error=err)

        # Build merged source list and compute overlap
        sources = []
        seen = {}
        all_queries = [query]

        if google_ok:
            all_queries.extend(google_res.queries or [])
            for s in google_res.sources:
                norm = _norm_url(s["url"])
                entry = {"title": s["title"], "url": s["url"], "snippet": s.get("snippet", ""), "engine": "google"}
                seen[norm] = entry
                sources.append(entry)

        overlap_count = 0
        if ddg_ok:
            for s in ddg_res.value:
                norm = _norm_url(s["url"])
                if norm in seen:
                    seen[norm]["engine"] = "both"
                    if s.get("snippet") and not seen[norm].get("snippet"):
                        seen[norm]["snippet"] = s["snippet"]
                    overlap_count += 1
                else:
                    entry = {"title": s["title"], "url": s["url"], "snippet": s.get("snippet", ""), "engine": "duckduckgo"}
                    seen[norm] = entry
                    sources.append(entry)

        # Deduplicated sources
        unique_sources = list(seen.values())
        total_unique = len(unique_sources)
        corroboration = (overlap_count / total_unique) if total_unique > 0 else 0.0

        if ddg_ok and google_ok:
            tier = "dual_verified"
            # Combine synthesized text
            texts = []
            if google_res.text:
                texts.append(f"[Google Grounding]: {google_res.text}")
            ddg_snippets = [f"- {s['title']}: {s.get('snippet', '')}" for s in ddg_res.value if s.get("snippet")]
            if ddg_snippets:
                texts.append("[DuckDuckGo Evidence]:\n" + "\n".join(ddg_snippets[:4]))
            summary_text = "\n\n".join(texts)
        elif google_ok:
            tier = "google"
            summary_text = google_res.text or "\n".join(s.get("snippet", "") for s in unique_sources)
        else:
            tier = "duckduckgo"
            summary_text = "\n".join(f"- {s['title']}: {s.get('snippet', '')}" for s in unique_sources)

        return DualGroundingResult(
            ok=True,
            tier=tier,
            corroboration_score=round(corroboration, 3),
            sources=unique_sources,
            summary_text=summary_text,
            queries=list(dict.fromkeys(all_queries)),
        )

    async def _run_ddg(self, query: str, timeout: float):  # noqa: ASYNC109 - explicit per-call deadline is part of the API
        try:
            r = self.ddg_fn(query, max_results=5, timeout=timeout)
            return await r if inspect.isawaitable(r) else r
        except Exception as e:
            log.warning("DuckDuckGo stream failed: %s", e)
            return Result.failure(ProviderDown(str(e), cause=e))

    async def _run_google(self, query: str, timeout: float):  # noqa: ASYNC109 - explicit per-call deadline is part of the API
        try:
            r = self.google.search(query, timeout=timeout)
            return await r if inspect.isawaitable(r) else r
        except Exception as e:
            log.warning("Google Grounding stream failed: %s", e)
            return GroundingResult(available=False, error=str(e), engine="google")

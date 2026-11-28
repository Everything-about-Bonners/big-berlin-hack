"""Tavily: finds and extracts OFFICIAL pages (service.berlin.de, gesetze-im-internet.de, ...).
Owner: lane:core. Live implementation: POST https://api.tavily.com/search with include_domains.

Failure policy (the demo must not break): if the live call fails or returns no official page,
we fall back to the hand-checked pages in stub_data (they keep their own as_of date) and mode()
says so. With AMTSHELFER_ALLOW_STUBS=0 the failure raises IntegrationError instead (HTTP 502)."""

import logging
from datetime import date

import httpx
from pydantic import BaseModel

from app.config import TIMEOUT_S, IntegrationError, allow_stubs, key_mode, require
from app.domains import OFFICIAL_DOMAINS, is_official, official_domains, settings  # noqa: F401 (re-export)
from app.integrations import stub_data

log = logging.getLogger(__name__)

IMPLEMENTED = True
SEARCH_URL = "https://api.tavily.com/search"

# Live results only, keyed by (query, max_results, day) so as_of never goes stale and the stub
# is never cached (setting the key later takes effect on the next call).
_cache: dict[tuple[str, int, str], list["Page"]] = {}
_last_fallback: str | None = None
# One pooled client per process (thread-safe): keep-alive saves the TLS handshake on every search.
_client = httpx.Client(timeout=TIMEOUT_S, limits=httpx.Limits(max_connections=32, max_keepalive_connections=16))


class Page(BaseModel):
    title: str
    url: str
    content: str
    as_of: str


def mode() -> str:
    base = key_mode(IMPLEMENTED, "TAVILY_API_KEY")
    if base == "live" and _last_fallback:
        return f"live (last call fell back to checked pages: {_last_fallback})"
    return base


def _stub_pages(max_results: int) -> list[Page]:
    return [Page(as_of=stub_data.AS_OF, **p) for p in stub_data.OFFICIAL_PAGES][:max_results]


def _live_search(key: str, query: str, max_results: int, client: httpx.Client | None = None,
                 domains: list[str] | None = None) -> list[Page]:
    payload = {"query": query, "max_results": max_results}
    if domains:                       # optional narrowing; by default the whole web is searched
        allowed = [d for d in domains if any(d == od or d.endswith("." + od) for od in official_domains())]
        if allowed:
            payload["include_domains"] = allowed
    headers = {"Authorization": f"Bearer {key}"}
    try:
        response = (client or _client).post(SEARCH_URL, headers=headers, json=payload)
        response.raise_for_status()
        data = response.json()
    except (httpx.HTTPError, ValueError) as e:
        raise IntegrationError(f"Tavily search failed: {type(e).__name__}: {e}") from e

    today = date.today().isoformat()
    pages = [
        Page(title=item.get("title") or item["url"], url=item["url"], content=item.get("content") or "", as_of=today)
        for item in data.get("results", [])
        if item.get("url")
    ]
    return pages[:max_results]




def search_official(query: str, max_results: int = 5, client: httpx.Client | None = None,
                    domains: list[str] | None = None) -> list[Page]:
    """Return official pages for the query. Every page carries the date it was fetched (as_of)."""
    global _last_fallback
    key = require("TAVILY_API_KEY", "Tavily", IMPLEMENTED)
    if not IMPLEMENTED or key is None:
        return _stub_pages(max_results)

    if domains is not None:
        domains = [d for d in domains if any(d == od or d.endswith("." + od) for od in official_domains())] or None

    cache_key = (query, max_results, date.today().isoformat(), tuple(domains or ()))
    if cache_key in _cache:
        return _cache[cache_key]

    try:
        # Official (government) pages first; the open web only fills gaps, labelled as unofficial in the UI.
        pages = [p for p in _live_search(key, query, max_results, client, domains or official_domains())
                 if is_official(p.url)]
        if settings().get("web_fallback", True) and len(pages) < int(settings().get("min_official", 3)):
            seen = {p.url for p in pages}
            extra = [p for p in _live_search(key, query, max_results, client, None) if p.url not in seen]
            pages = (pages + extra)[:max_results]
        if not pages:
            raise IntegrationError("Tavily returned no results")
    except IntegrationError as e:
        if not allow_stubs():
            raise
        log.warning("%s; falling back to hand-checked official pages", e)
        from app.log import log_structured
        log_structured("warn", 200, f"fallback to checked pages: {e}", "tavily")
        _last_fallback = str(e)
        return _stub_pages(max_results)
    _last_fallback = None
    _cache[cache_key] = pages
    return pages

"""Tavily: finds and extracts OFFICIAL pages (service.berlin.de, gesetze-im-internet.de, ...).
Owner: lane:core. Live implementation: POST https://api.tavily.com/search with include_domains.

Failure policy (the demo must not break): if the live call fails or returns no official page,
we fall back to the hand-checked pages in stub_data (they keep their own as_of date) and mode()
says so. With AMTSHELFER_ALLOW_STUBS=0 the failure raises IntegrationError instead (HTTP 502)."""

import hashlib
import json
import logging
import os
import time
from datetime import date

import httpx
from pydantic import BaseModel

from app import singleflight
from app.config import TIMEOUT_S, IntegrationError, allow_stubs, key_mode, require
from app.domains import OFFICIAL_DOMAINS, is_official, official_domains, settings  # noqa: F401 (re-export)
from app.integrations import stub_data
from app.providers import InstrumentedClient

log = logging.getLogger(__name__)

IMPLEMENTED = True
SEARCH_URL = "https://api.tavily.com/search"

# Live results only (the stub is never cached), in the shared store (Redis: all workers and containers, kept
# across deploys) for PAGE_TTL_S. Every page keeps the date it was fetched (as_of). Identical searches running
# at the same moment share one Tavily call (app/singleflight.py): the free tier has ~1000 credits a month.
PAGE_TTL_S = float(os.environ.get("TAVILY_CACHE_TTL_S", str(24 * 3600)))
_cache: dict[str, tuple[float, list["Page"]]] = {}      # per-process copy (L1): key -> (expires, pages)
_last_fallback: str | None = None
# One pooled client per process (thread-safe): keep-alive saves the TLS handshake on every search.
# Wrapped: backpressure, circuit breaker, daily cap, metrics (app/providers.py).
_client = InstrumentedClient("tavily", httpx.Client(
    timeout=TIMEOUT_S, limits=httpx.Limits(max_connections=32, max_keepalive_connections=16)))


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


def _stub_pages(max_results: int = 5, query: str = "", domains: list[str] | None = None) -> list[Page]:
    pages = [Page(as_of=stub_data.AS_OF, **p) for p in stub_data.OFFICIAL_PAGES]
    q_low = query.lower()

    if q_low:
        def score(p: Page) -> int:
            s = 0
            t_low = p.title.lower()
            u_low = p.url.lower()
            c_low = p.content.lower()

            if (("sperrkonto" in q_low or ("blocked" in q_low and "account" in q_low))
                    and ("sperrkonto" in u_low or "sperrkonto" in t_low)):
                s += 100
            if "basiskonto" in q_low and "basiskonto" in u_low:
                s += 100
            if "kindergeld" in q_low and "kindergeld" in u_low:
                s += 100
            if "wohngeld" in q_low and "wohngeld" in u_low:
                s += 100
            if "rundfunk" in q_low and "rundfunk" in u_low:
                s += 100
            if "gewerbe" in q_low and "gewa" in u_low:
                s += 100
            if ("anmeldung" in q_low or "wohnung" in q_low) and ("anmeld" in u_low or "dienstleistung/120686" in u_low):
                s += 50
            if ("bmg" in q_low or "meldegesetz" in q_low) and "bmg" in u_low:
                s += 50

            for token in q_low.split():
                if len(token) > 3:
                    if token in u_low:
                        s += 10
                    if token in t_low:
                        s += 5
                    if token in c_low:
                        s += 1
            return s

        scored = [(score(p), p) for p in pages]
        if any(s > 0 for s, _ in scored):
            scored.sort(key=lambda x: x[0], reverse=True)
            pages = [p for _, p in scored]

    if domains:
        matching = []
        other = []
        for p in pages:
            host = p.url.split("/")[2].removeprefix("www.").split(":")[0].lower()
            if any(host == d or host.endswith("." + d) for d in domains):
                matching.append(p)
            else:
                other.append(p)
        pages = matching + other

    return pages[:max_results]


def _live_search(key: str, query: str, max_results: int, client: httpx.Client | None = None,
                 domains: list[str] | None = None) -> list[Page]:
    payload = {"query": query, "max_results": max_results}
    if domains:                       # optional narrowing; by default the whole web is searched
        od_list = official_domains()
        allowed = [d for d in domains if any(d == od or d.endswith("." + od) for od in od_list)]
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
    key = require("TAVILY_API_KEY", "Tavily", IMPLEMENTED)
    if not IMPLEMENTED or key is None:
        return _stub_pages(max_results, query=query, domains=domains)

    if domains is not None:
        od_list = official_domains()
        domains = [d for d in domains if any(d == od or d.endswith("." + od) for od in od_list)] or None

    cache_key = hashlib.sha256(json.dumps([query, max_results, sorted(domains or ())]).encode()).hexdigest()
    cached, lease = singleflight.lead_or_wait(f"tavily:{cache_key}", lambda: _cache_get(cache_key),
                                              wait_s=15, kind="tavily")
    if cached is not None:
        return cached
    try:
        return _search_live(key, query, max_results, client, domains, cache_key)
    finally:
        lease.release()


def _cache_get(cache_key: str) -> list[Page] | None:
    from app import metrics, store
    hit = _cache.get(cache_key)
    if hit and hit[0] > time.time():
        metrics.inc("bbh_cache_total", cache="tavily", result="hit")
        return hit[1]
    raw = store.get(f"tavily:{cache_key}")
    if raw is not None:
        pages = [Page(**p) for p in raw]
        _cache_local(cache_key, pages)
        metrics.inc("bbh_cache_total", cache="tavily", result="hit")
        return pages
    return None


def _cache_local(cache_key: str, pages: list[Page]) -> None:
    if len(_cache) > 500:
        _cache.clear()
    _cache[cache_key] = (time.time() + min(PAGE_TTL_S, 600), pages)   # L1 for 10 min, the store holds 24 h


def _search_live(key: str, query: str, max_results: int, client: httpx.Client | None,
                 domains: list[str] | None, cache_key: str) -> list[Page]:
    global _last_fallback
    from app import metrics, store
    metrics.inc("bbh_cache_total", cache="tavily", result="miss")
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
        return _stub_pages(max_results, query=query, domains=domains)
    _last_fallback = None
    _cache_local(cache_key, pages)
    store.put(f"tavily:{cache_key}", [p.model_dump() for p in pages], PAGE_TTL_S)
    return pages


EXTRACT_URL = "https://api.tavily.com/extract"


def search_domains(query: str, domains: list[str], max_results: int = 5) -> list[Page]:
    """Live search restricted to the given official domains, official results only. No stub fallback and no
    open-web fill-up (used by app/actions.py, which caches the whole lookup). Raises IntegrationError."""
    key = require("TAVILY_API_KEY", "Tavily", IMPLEMENTED)
    if not key:
        raise IntegrationError("Tavily: TAVILY_API_KEY is not set")
    if not domains:
        return []
    from app import store
    cache_key = "tavily-dom:" + hashlib.sha256(json.dumps([query, max_results, sorted(domains)]).encode()).hexdigest()
    raw = store.get(cache_key)
    if raw is not None:
        return [Page(**p) for p in raw]
    pages = [p for p in _live_search(key, query, max_results, None, domains) if is_official(p.url)]
    if pages:
        store.put(cache_key, [p.model_dump() for p in pages], PAGE_TTL_S)
    return pages


def extract(urls: list[str]) -> list[Page]:
    """Full page text (markdown, links kept) of official pages via Tavily Extract (1 credit per 5 pages).
    Non-official URLs are never sent. Raises IntegrationError on failure; pages that failed are left out.
    Cached in the shared store for PAGE_TTL_S like search results."""
    from app import store
    key = require("TAVILY_API_KEY", "Tavily", IMPLEMENTED)
    if not key:
        raise IntegrationError("Tavily: TAVILY_API_KEY is not set")
    urls = [u for u in dict.fromkeys(urls) if is_official(u)][:5]
    if not urls:
        return []
    cache_key = "tavily-extract:" + hashlib.sha256(json.dumps(sorted(urls)).encode()).hexdigest()
    raw = store.get(cache_key)
    if raw is not None:
        return [Page(**p) for p in raw]
    try:
        r = _client.post(EXTRACT_URL, headers={"Authorization": f"Bearer {key}"},
                         json={"urls": urls, "format": "markdown", "extract_depth": "basic"})
        r.raise_for_status()
        data = r.json()
    except (httpx.HTTPError, ValueError) as e:
        raise IntegrationError(f"Tavily extract failed: {type(e).__name__}") from e
    today = date.today().isoformat()
    pages = [Page(title=item["url"], url=item["url"], content=item.get("raw_content") or "", as_of=today)
             for item in data.get("results") or [] if item.get("url") and is_official(item["url"])]
    if pages:
        store.put(cache_key, [p.model_dump() for p in pages], PAGE_TTL_S)
    return pages

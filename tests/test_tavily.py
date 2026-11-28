"""Tavily live path with a mocked HTTP transport (no real key or network needed)."""

import json
from datetime import date

import httpx
import pytest

from app.config import IntegrationError
from app.integrations import stub_data, tavily


@pytest.fixture(autouse=True)
def live_key(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "test-key")
    tavily._cache.clear()
    tavily._last_fallback = None
    yield
    tavily._cache.clear()
    tavily._last_fallback = None


def mock_client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_live_request_and_mapping():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers["authorization"]
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"results": [
            {"title": "Anmeldung", "url": "https://service.berlin.de/dienstleistung/120686/", "content": "zwei Wochen"},
            {"title": "no url"},
        ]})

    pages = tavily.search_official("Anmeldung Berlin", max_results=3, client=mock_client(handler))
    assert seen["auth"] == "Bearer test-key"
    assert "include_domains" not in seen["body"]  # whole web; official pages are ranked first
    assert seen["body"]["max_results"] == 3
    assert [p.url for p in pages] == ["https://service.berlin.de/dienstleistung/120686/"]
    assert pages[0].as_of == date.today().isoformat()
    assert tavily.mode() == "live"


def test_live_results_are_cached():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(200, json={"results": [{"title": "t", "url": "https://berlin.de/x", "content": "c"}]})

    client = mock_client(handler)
    tavily.search_official("q", client=client)
    first = len(calls)          # 1 official search, plus 1 open-web search when official pages are too few
    tavily.search_official("q", client=client)
    assert len(calls) == first


@pytest.mark.parametrize("response", [
    httpx.Response(500, text="boom"),
    httpx.Response(200, json={"results": []}),
    httpx.Response(200, text="not json"),
])
def test_failure_or_empty_falls_back_to_checked_pages(response):
    pages = tavily.search_official("q", client=mock_client(lambda r: response))
    assert pages and pages[0].as_of == stub_data.AS_OF
    assert tavily.mode().startswith("live (last call fell back")
    assert not tavily._cache  # fallback is never cached


def test_timeout_falls_back():
    def handler(request):
        raise httpx.ReadTimeout("slow", request=request)

    assert tavily.search_official("q", client=mock_client(handler))


def test_failure_raises_when_stubs_disallowed(monkeypatch):
    monkeypatch.setenv("AMTSHELFER_ALLOW_STUBS", "0")
    with pytest.raises(IntegrationError, match="Tavily"):
        tavily.search_official("q", client=mock_client(lambda r: httpx.Response(503)))


def test_ask_survives_tavily_outage(client, monkeypatch):
    def boom(*a, **kw):
        raise IntegrationError("Tavily search failed: test")

    monkeypatch.setattr(tavily, "_live_search", boom)
    r = client.post("/api/ask", json={"message": "I moved from Bonn to Berlin"})
    assert r.status_code == 200
    assert r.json()["checklist"], "fallback pages must still produce a sourced checklist"


def test_ask_returns_502_when_stubs_disallowed(client, monkeypatch):
    def boom(*a, **kw):
        raise IntegrationError("Tavily search failed: test")

    from app.integrations import gemini

    monkeypatch.setattr(gemini, "IMPLEMENTED", False)  # isolate the Tavily failure
    monkeypatch.setattr(tavily, "_live_search", boom)
    monkeypatch.setenv("AMTSHELFER_ALLOW_STUBS", "0")
    r = client.post("/api/ask", json={"message": "I moved from Bonn to Berlin"})
    assert r.status_code == 502
    assert "Tavily" in r.json()["detail"]


def test_stub_pages_sperrkonto():
    pages = tavily._stub_pages(max_results=5, query="Sperrkonto eröffnen als Student Voraussetzungen Unterlagen")
    assert pages
    assert pages[0].url == "https://www.auswaertiges-amt.de/de/sperrkonto/375486"
    assert "Sperrkonto" in pages[0].title


"""Source check (#27): every checklist source is official, dated, and answers HTTP 200.

The domain and `as_of` checks are offline and always run. The HTTP-200 check needs network:
each URL is tried on its own; URLs the network cannot reach (timeout, refused, TLS error, ...)
are reported and skipped one by one, and every URL that *was* reached must answer 200.
The test only skips as a whole if no URL at all could be reached.
"""

import datetime
import warnings
from urllib.parse import urlparse

import httpx
import pytest

from app.integrations.tavily import OFFICIAL_DOMAINS
from tests.test_demo_flow import DEMO

TIMEOUT = httpx.Timeout(8.0, connect=5.0)


def _checklist_sources(client):
    r = client.post("/api/ask", json={"message": DEMO["message"], "move_in_date": DEMO["move_in_date"]})
    assert r.status_code == 200
    checklist = r.json()["checklist"]
    assert len(checklist) > 0
    sources = [s for item in checklist for s in item.get("sources", [])]
    assert sources, "checklist has no sources"
    return sources


def _is_official(url):
    host = urlparse(url).netloc
    return any(host == d or host.endswith("." + d) for d in OFFICIAL_DOMAINS)


def test_checklist_sources_are_official_and_dated(client):
    for source in _checklist_sources(client):
        assert source.get("as_of"), f"source {source.get('url')} has no as_of"
        datetime.date.fromisoformat(source["as_of"])  # YYYY-MM-DD
        assert _is_official(source["url"]), f"{source['url']} is not on an official domain: {OFFICIAL_DOMAINS}"


RATE_LIMITED = {429, 503}


def test_checklist_urls_answer_200(client):
    urls = sorted({s["url"] for s in _checklist_sources(client)})
    statuses, unreachable = {}, {}
    with httpx.Client(timeout=TIMEOUT, follow_redirects=True) as http:
        for url in urls:
            try:
                resp = http.head(url)
                if resp.status_code != 200:  # some servers reject HEAD; GET is the real test
                    resp = http.get(url)
                if resp.status_code in RATE_LIMITED:
                    # Rate limiting (429/503 from CI runners) says nothing about the page existing.
                    unreachable[url] = f"HTTP {resp.status_code} (rate limited)"
                    continue
                statuses[url] = resp.status_code
            except httpx.HTTPError as exc:
                unreachable[url] = f"{type(exc).__name__}: {exc}"

    for url, reason in unreachable.items():
        msg = f"source check: {url} not reachable from this network, HTTP 200 not verified ({reason})"
        warnings.warn(msg, stacklevel=2)
    if not statuses:
        pytest.skip(f"no checklist URL reachable from this network: {unreachable}")

    bad = {u: code for u, code in statuses.items() if code != 200}
    assert not bad, f"checklist URLs not answering 200: {bad}"

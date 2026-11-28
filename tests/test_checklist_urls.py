import datetime
from urllib.parse import urlparse

import httpx
import pytest

from app.integrations.tavily import OFFICIAL_DOMAINS
from tests.test_demo_flow import DEMO


def test_checklist_urls_are_valid_and_reachable(client):
    r = client.post("/api/ask", json={"message": DEMO["message"], "move_in_date": DEMO["move_in_date"]})
    assert r.status_code == 200
    body = r.json()

    checklist = body["checklist"]
    assert len(checklist) > 0

    urls_to_check = set()
    for item in checklist:
        for source in item.get("sources", []):
            assert "as_of" in source
            assert source["as_of"] is not None
            # Basic validation of date string YYYY-MM-DD
            datetime.date.fromisoformat(source["as_of"])
            urls_to_check.add(source["url"])

    for url in urls_to_check:
        parsed = urlparse(url)

        # Ensure it belongs to an official domain
        is_official = False
        for domain in OFFICIAL_DOMAINS:
            if parsed.netloc == domain or parsed.netloc.endswith("." + domain):
                is_official = True
                break
        assert is_official, f"URL {url} does not belong to an official domain: {OFFICIAL_DOMAINS}"

        # Ensure it answers HTTP 200
        try:
            resp = httpx.head(url, timeout=10, follow_redirects=True)
            if resp.status_code == 405:  # fallback to GET if HEAD is not allowed
                resp = httpx.get(url, timeout=10, follow_redirects=True)
            assert resp.status_code == 200, f"URL {url} returned {resp.status_code}"
        except httpx.TimeoutException:
            # We are in a sandbox that might block some network access
            pytest.skip(f"Network access to {url} blocked or timed out in sandbox")
        except httpx.ConnectError:
            pytest.skip(f"Network access to {url} refused in sandbox")

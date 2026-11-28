"""Direct actions per city (app/actions.py, GET /api/actions): verifier, cache, stub mode, failure policy."""

import pytest
from fastapi import HTTPException

from app import actions, store
from app.integrations import gemini, tavily
from app.integrations.tavily import Page

HAMBURG = "https://www.hamburg.de/service/info/11252/"
PAGE = Page(title="Anmeldung", url=HAMBURG, as_of="2026-11-29", content=(
    "# Wohnung anmelden\n[Termin online buchen](https://serviceportal.hamburg.de/termin/anmeldung)\n"
    "[Online-Dienst](/service/online/anmelden/)\n[Fremdseite](https://example.com/termin)\n"
    "Telefon: **040 115** \n Adresse: Kundenzentrum Mitte\nMusterstraße 1\n20095 Hamburg\n"
    "Öffnungszeiten: Mo–Fr 7:00–19:00 Uhr\n[Servicekonto](http://www.hamburg.de/servicekonto/)\n"
    "place Adresse\n:   **Stadthaus**\n\n    Otto-Schill-Straße 2\n\n    04109 Leipzig\n"))


def cand(kind, value, url=HAMBURG, step="appointment"):
    return {"kind": kind, "label": f"{kind} label", "value": value, "step": step, "source_url": url}


def test_verify_keeps_only_values_on_the_official_page():
    kept = actions.verify([
        cand("booking", "https://serviceportal.hamburg.de/termin/anmeldung"),       # link on the page
        cand("online_service", "/service/online/anmelden/", step="register"),          # relative link as written
        cand("booking", "https://example.com/termin"),                                 # on the page, not official
        cand("booking", "https://www.hamburg.de/invented/booking"),                    # official host, not on page
        cand("phone", "040 115"),
        cand("phone", "040 999 999"),                                                  # not on the page
        cand("phone", "call us"),                                                      # not a phone number
        cand("address", "Musterstraße 1, 20095 Hamburg"),                              # lines joined by a comma
        cand("address", "Erfundene Straße 9"),
        cand("hours", "Mo–Fr 7:00–19:00 Uhr"),
        cand("phone", "040 115", url="https://www.hamburg.de/other/"),                 # source page not extracted
        cand("phone", "040 115"),                                                      # duplicate
    ], [PAGE])
    got = [(a.kind, a.value, a.step) for a in kept]
    assert got == [
        ("online_service", "https://www.hamburg.de/service/online/anmelden/", "register"),
        ("booking", "https://serviceportal.hamburg.de/termin/anmeldung", "appointment"),
        ("phone", "040 115", "appointment"),
        ("address", "Musterstraße 1, 20095 Hamburg", "appointment"),
        ("hours", "Mo–Fr 7:00–19:00 Uhr", "appointment"),
    ]
    assert all(a.source.url == HAMBURG and a.source.as_of == "2026-11-29" for a in kept)


def test_verify_multiline_address_and_http_link():
    kept = actions.verify([cand("address", "Stadthaus\n\n    Otto-Schill-Straße 2\n\n    04109 Leipzig"),
                           cand("account", "http://www.hamburg.de/servicekonto/", step="account")], [PAGE])
    assert [(a.kind, a.value) for a in kept] == [("account", "https://www.hamburg.de/servicekonto/"),
                                                 ("address", "Stadthaus Otto-Schill-Straße 2 04109 Leipzig")]


def test_verify_step_follows_kind_and_cap():
    many = [cand("booking", "https://serviceportal.hamburg.de/termin/anmeldung", step="register"),
            cand("account", "https://www.hamburg.de/service/info/11252/", step="register")]
    kept = actions.verify(many, [PAGE])
    assert {(a.kind, a.step) for a in kept} == {("booking", "appointment"), ("account", "account")}
    lots = [{**cand("phone", "040 115"), "value": "040 115"}] + [cand("hours", "Mo–Fr 7:00–19:00 Uhr")] * 20
    assert len(actions.verify(lots, [PAGE])) <= actions.MAX_ACTIONS


@pytest.fixture
def live(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "test")
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    calls = {"search": 0, "extract": 0, "gemini": 0}

    def search(q, domains, max_results=5):
        calls["search"] += 1
        assert domains and all("hamburg" in d for d in domains)
        return [Page(title="Anmeldung – hamburg.de", url=HAMBURG, content="snippet", as_of="2026-11-29")]

    def extract(urls):
        calls["extract"] += 1
        return [PAGE]

    def extract_actions(city, service, pages, budget=15.0):
        calls["gemini"] += 1
        return [cand("booking", "https://serviceportal.hamburg.de/termin/anmeldung"), cand("phone", "040 666")]

    monkeypatch.setattr(tavily, "search_domains", search)
    monkeypatch.setattr(tavily, "extract", extract)
    monkeypatch.setattr(gemini, "extract_actions", extract_actions)
    return calls


def test_live_lookup_is_verified_and_cached(live, client):
    r = client.get("/api/actions", params={"city": "Hamburg", "service": "anmeldung"})
    assert r.status_code == 200
    body = r.json()
    assert body["mode"] == "live"
    assert [(a["kind"], a["value"]) for a in body["actions"]] == [
        ("booking", "https://serviceportal.hamburg.de/termin/anmeldung")]          # invented phone dropped
    assert body["actions"][0]["source"]["title"] == "Anmeldung – hamburg.de"
    again = client.get("/api/actions", params={"city": "hamburg", "service": "anmeldung"}).json()
    assert again["mode"] == "live (cached)" and again["actions"] == body["actions"]
    assert live == {"search": 2, "extract": 1, "gemini": 1}                           # second call: no provider call


def test_unsupported_service_spends_nothing(live, client):
    r = client.get("/api/actions", params={"city": "Hamburg", "service": "bank_account"}).json()
    assert r["actions"] == [] and live == {"search": 0, "extract": 0, "gemini": 0}


@pytest.mark.parametrize("where", ["search", "gemini"])
def test_provider_failure_is_empty_with_200(live, client, monkeypatch, where):
    def boom(*a, **k):
        raise HTTPException(503, "down") if where == "gemini" else tavily.IntegrationError("down")
    monkeypatch.setattr(gemini if where == "gemini" else tavily,
                        "extract_actions" if where == "gemini" else "search_domains", boom)
    r = client.get("/api/actions", params={"city": "Hamburg", "service": "anmeldung"})
    assert r.status_code == 200 and r.json()["actions"] == [] and r.json()["mode"].startswith("failed")
    assert store.get("actions:hamburg:anmeldung")["failed"]                          # retried after FAIL_TTL_S


def test_stub_mode_berlin_checked_set_other_cities_empty(monkeypatch, client):
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    b = client.get("/api/actions", params={"city": "Berlin", "service": "anmeldung"}).json()
    assert b["mode"] == "live (hand-checked)"
    kinds = {a["kind"]: a for a in b["actions"]}
    assert kinds["booking"]["value"] == "https://service.berlin.de/terminvereinbarung/"
    assert kinds["phone"]["value"] == "(030) 115" and kinds["account"]["step"] == "account"
    from app.domains import is_official
    assert all(is_official(a["value"]) for a in b["actions"] if a["kind"] in actions.URL_KINDS)
    assert all(is_official(a["source"]["url"]) for a in b["actions"])
    h = client.get("/api/actions", params={"city": "Hamburg", "service": "anmeldung"}).json()
    assert h["actions"] == []


def test_timeout_returns_empty(monkeypatch, client):
    import time

    from app import api
    monkeypatch.setattr(api, "ACTIONS_BUDGET_S", 0.05)
    monkeypatch.setattr(actions, "discover", lambda c, s: time.sleep(0.5))
    r = client.get("/api/actions", params={"city": "Berlin", "service": "anmeldung"})
    assert r.status_code == 200 and r.json() == {"city": "Berlin", "service": "anmeldung", "actions": [],
                                                 "mode": "failed (timeout)"}


def test_bad_params_are_rejected(client):
    assert client.get("/api/actions", params={"city": "Berlin", "service": "DROP TABLE"}).status_code == 422
    assert client.get("/api/actions", params={"city": "x" * 200, "service": "anmeldung"}).status_code == 422


def test_tavily_extract_sends_only_official_urls_and_caches(monkeypatch):
    import httpx
    monkeypatch.setenv("TAVILY_API_KEY", "test")
    sent = []

    class Fake:
        def post(self, url, headers=None, json=None):
            sent.append(json)
            return httpx.Response(200, json={"results": [{"url": u, "raw_content": "# Seite"} for u in json["urls"]]},
                                  request=httpx.Request("POST", url))

    monkeypatch.setattr(tavily, "_client", Fake())
    urls = ["https://service.berlin.de/terminvereinbarung/", "https://example.com/x"]
    pages = tavily.extract(urls)
    assert [p.url for p in pages] == ["https://service.berlin.de/terminvereinbarung/"]
    assert sent[0]["urls"] == ["https://service.berlin.de/terminvereinbarung/"] and sent[0]["format"] == "markdown"
    assert tavily.extract(urls) == pages and len(sent) == 1                            # cached


def test_berlin_live_uses_hand_checked_set_without_credits(live, client):
    b = client.get("/api/actions", params={"city": "Berlin", "service": "anmeldung"}).json()
    assert b["mode"] == "live (hand-checked)" and len(b["actions"]) == 5
    assert live == {"search": 0, "extract": 0, "gemini": 0}


def test_hand_checked_set_respects_the_live_allowlist(monkeypatch):
    from app import domains
    monkeypatch.setattr(domains, "settings", lambda: {**domains.DEFAULT_SETTINGS,
                                                      "official_domains": ["berlin.de", "service.berlin.de"]})
    domains._settings_cache.clear()
    try:
        kinds = [a.kind for a in actions.checked("berlin", "anmeldung")]
        assert "online_service" not in kinds and "booking" in kinds      # gemeinsamonline.de not on that list
    finally:
        domains._settings_cache.clear()


def test_caps_prevent_credit_burn(monkeypatch, client):
    monkeypatch.setenv("TAVILY_API_KEY", "test")
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "0")

    from datetime import date

    from app import citydomains, store
    citydomains._local.clear()
    store.clear()

    calls = {"search": 0}

    def mock_search(query, cands):
        calls["search"] += 1
        return []

    monkeypatch.setattr(citydomains, "_search", mock_search)

    for i in range(101):
        chars = "".join(chr(ord('a') + (i // (26**j)) % 26) for j in range(3))
        city = f"Dorf{chars}"
        r = client.get("/api/actions", params={"city": city, "service": "anmeldung"})
        assert r.status_code == 200
        assert r.json()["mode"] == "live (no official city site)"

    assert calls["search"] == 100

    day = f"actions:new:{date.today().isoformat()}"
    assert store.get(day) is None

    r = client.get("/api/actions", params={"city": "Zz1", "service": "anmeldung"})
    assert r.status_code == 200
    assert r.json()["mode"] == "live (no official city site)"


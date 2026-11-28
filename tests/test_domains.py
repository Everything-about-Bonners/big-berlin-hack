
from app.agent import CITY_DOMAINS, city_domains
from app.domains import DEFAULT_OFFICIAL_DOMAINS, OFFICIAL_DOMAINS, get_official_domains
from app.integrations import tavily
from app.integrations.tavily import is_official


def test_domains_allowlist_loaded():
    assert len(OFFICIAL_DOMAINS) > 20
    assert "verwaltung.bund.de" in OFFICIAL_DOMAINS
    assert "service.berlin.de" in OFFICIAL_DOMAINS
    assert "auswaertiges-amt.de" in OFFICIAL_DOMAINS
    assert "bafög.de" in OFFICIAL_DOMAINS
    # Punycode version of bafög.de
    assert "xn--bafg-7qa.de" in OFFICIAL_DOMAINS


def test_domains_fallback_when_docs_missing(tmp_path):
    missing_path = tmp_path / "nonexistent_docs" / "amtshelfer.md"
    domains = get_official_domains(missing_path)
    assert domains == DEFAULT_OFFICIAL_DOMAINS
    assert "verwaltung.bund.de" in domains
    assert "auswaertiges-amt.de" in domains
    assert "xn--bafg-7qa.de" in domains


def test_is_official_validation():
    assert is_official("https://service.berlin.de/dienstleistung/120686/")
    assert is_official("https://www.bafög.de/bafoeg/de/antrag-stellen/")
    assert is_official("https://www.auswaertiges-amt.de/de/sperrkonto/375486")
    assert is_official("https://subdomain.muenchen.de/page")
    assert is_official("https://service.berlin.de:443/dienstleistung/120686/")
    assert not is_official("https://random-scam-site.com/anmeldung")
    assert not is_official("https://not-berlin.de/fake")
    assert not is_official("https://fakeberlin.de")


def test_city_domains_scoping():
    munich = city_domains("Munich")
    assert "muenchen.de" in munich
    assert "stadt.muenchen.de" in munich
    assert "verwaltung.bund.de" in munich
    assert "service.berlin.de" not in munich
    assert "stadt-koeln.de" not in munich
    assert "hamburg.de" not in munich

    berlin = city_domains("Berlin")
    assert "service.berlin.de" in berlin
    assert "berlin.de" in berlin
    assert "verwaltung.bund.de" in berlin
    assert "muenchen.de" not in berlin
    assert "stadt-koeln.de" not in berlin

    cologne = city_domains("Cologne")
    assert "stadt-koeln.de" in cologne
    assert "service.berlin.de" not in cologne

    # Unknown city falls back to federal domains
    unknown = city_domains("UnknownCity")
    assert "verwaltung.bund.de" in unknown
    assert "service.berlin.de" not in unknown

    # All domains returned for any city must strictly exist in OFFICIAL_DOMAINS
    for city in list(CITY_DOMAINS.keys()) + ["UnknownCity", "Munich", "Köln"]:
        assert all(d in OFFICIAL_DOMAINS for d in city_domains(city))


def test_tavily_never_narrows_to_unauthorized_domains(monkeypatch):
    import json as _json

    import httpx

    monkeypatch.setenv("TAVILY_API_KEY", "test-key")
    tavily._cache.clear()
    sent = []

    def handler(request):
        sent.append(_json.loads(request.content).get("include_domains"))
        return httpx.Response(200, json={"results": [{"title": "t", "url": "https://berlin.de/x", "content": "c"}]})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    tavily.search_official("query", client=client, domains=["malicious-scam.com", "fake.gov"])
    # Unauthorized narrowing is ignored: the official search uses the allowlist, the gap-filler is the open web.
    assert sent[0] and "malicious-scam.com" not in sent[0]
    assert all(d is None or "fake.gov" not in d for d in sent)


def test_settings_file_overrides_allowlist(tmp_path, monkeypatch):
    import json as _json

    from app import domains

    f = tmp_path / "settings.json"
    f.write_text(_json.dumps({"official_domains": ["example.gov.de"], "web_fallback": False, "min_official": 1}))
    monkeypatch.setattr(domains, "SETTINGS_PATH", f)
    domains._settings_cache["t"] = 0
    assert domains.is_official("https://www.example.gov.de/x")
    assert not domains.is_official("https://service.berlin.de/x")
    assert domains.settings()["web_fallback"] is False
    domains._settings_cache["t"] = 0
    monkeypatch.setattr(domains, "SETTINGS_PATH", tmp_path / "missing.json")
    assert domains.is_official("https://service.berlin.de/x")

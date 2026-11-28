from unittest.mock import MagicMock

from app.agent import CITY_DOMAINS, city_domains
from app.domains import DEFAULT_OFFICIAL_DOMAINS, OFFICIAL_DOMAINS, get_official_domains
from app.integrations import tavily
from app.integrations.tavily import is_official


def test_domains_allowlist_loaded():
    assert len(OFFICIAL_DOMAINS) > 20
    assert "verwaltung.bund.de" in OFFICIAL_DOMAINS
    assert "service.berlin.de" in OFFICIAL_DOMAINS
    assert "bafög.de" in OFFICIAL_DOMAINS
    # Punycode version of bafög.de
    assert "xn--bafg-7qa.de" in OFFICIAL_DOMAINS


def test_domains_fallback_when_docs_missing(tmp_path):
    missing_path = tmp_path / "nonexistent_docs" / "amtshelfer.md"
    domains = get_official_domains(missing_path)
    assert domains == DEFAULT_OFFICIAL_DOMAINS
    assert "verwaltung.bund.de" in domains
    assert "xn--bafg-7qa.de" in domains


def test_is_official_validation():
    assert is_official("https://service.berlin.de/dienstleistung/120686/")
    assert is_official("https://www.bafög.de/bafoeg/de/antrag-stellen/")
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


def test_tavily_drops_unauthorized_domains(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "test-key")
    tavily._cache.clear()

    # If only unauthorized domains are requested, Tavily returns [] and makes no API call
    mock_client = MagicMock()
    res = tavily.search_official("query", client=mock_client, domains=["malicious-scam.com", "fake.gov"])
    assert res == []
    mock_client.post.assert_not_called()

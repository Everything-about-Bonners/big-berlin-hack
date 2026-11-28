from app.domains import OFFICIAL_DOMAINS
from app.integrations.tavily import is_official


def test_domains_allowlist_loaded():
    assert len(OFFICIAL_DOMAINS) > 20
    assert "verwaltung.bund.de" in OFFICIAL_DOMAINS
    assert "service.berlin.de" in OFFICIAL_DOMAINS
    assert "bafög.de" in OFFICIAL_DOMAINS
    # Punycode version of bafög.de
    assert "xn--bafg-7qa.de" in OFFICIAL_DOMAINS


def test_is_official_validation():
    assert is_official("https://service.berlin.de/dienstleistung/120686/")
    assert is_official("https://www.bafög.de/bafoeg/de/antrag-stellen/")
    assert is_official("https://subdomain.muenchen.de/page")
    assert not is_official("https://random-scam-site.com/anmeldung")
    assert not is_official("https://not-berlin.de/fake")

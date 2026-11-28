"""Gemini stub must still produce a sourced checklist when Tavily is live (different URLs)."""

from app.integrations import gemini, stub_data
from app.integrations.tavily import Page
from app.models import Situation


def test_stub_cites_live_tavily_urls_and_falls_back_to_checked_pages():
    live = [Page(title="Wohnung anmelden", url="https://service.berlin.de/dienstleistung/120686/de_plain",
                 content="...", as_of="2026-11-29")]
    _, items = gemini.write_checklist(Situation(to_city="Berlin"), live)
    by_id = {i.id: i for i in items}
    assert all(i.sources for i in items) and len(items) == 4
    assert by_id["register"].sources[0].url.endswith("/120686/de_plain")  # live page preferred
    assert by_id["register"].sources[0].as_of == "2026-11-29"
    appt = by_id["appointment"].sources[0]  # not in live results -> hand-checked page
    assert appt.url == "https://service.berlin.de/terminvereinbarung/" and appt.as_of == stub_data.AS_OF

def test_stub_cites_local_anmeldung_page_when_present():
    local = [Page(title="Local Anmeldung", url="local://berlin/anmeldung.md",
                  content="...", as_of="2026-11-29")]
    _, items = gemini.write_checklist(Situation(to_city="Berlin"), local)
    by_id = {i.id: i for i in items}
    assert by_id["register"].sources[0].url == "local://berlin/anmeldung.md"
    
    # Generic checklist test
    _, items = gemini.write_checklist(Situation(service="bank_account", to_city="Berlin"), local)
    by_id = {i.id: i for i in items}
    assert by_id["register"].sources[0].url == "local://berlin/anmeldung.md"

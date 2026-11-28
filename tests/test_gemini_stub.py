"""Gemini stub must still produce a sourced checklist when Tavily is live (different URLs)."""

from app.integrations import gemini, stub_data
from app.integrations.tavily import Page
from app.models import Situation


def test_classify_fallback():
    assert gemini.classify("I just had a newborn baby") == "kindergeld"
    assert gemini.classify("I have twins and need kindergeld") == "kindergeld"
    assert gemini.classify("I can't pay my rent") == "wohngeld"
    assert gemini.classify("I have a small pension") == "wohngeld"
    assert gemini.classify("I want to register in Berlin") == "anmeldung"
    assert gemini.classify("I want to open a bank account") == "bank_account"
    assert gemini.classify("Just asking about weather") == "other"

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

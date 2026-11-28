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
    assert gemini.classify("Just asking about weather") == "out_of_scope"
    assert gemini.classify("Where do I get a library card?") == "other"


def test_classify_registration_not_misrouted_by_substrings():
    # Regression (PR #130 review): "rent" inside other words and "child" must not steal Anmeldung.
    for q in ["I moved to a different flat, how do I register?",
              "My current address changed, how do I register?",
              "I moved in with my parents, how do I register my address?",
              "I moved to Berlin with my child. How do I register?",
              "I moved from Bonn to Berlin. How do I register?"]:
        assert gemini.classify(q) == "anmeldung", q
    assert gemini.classify("My parents moved to a different flat") == "anmeldung"
    assert gemini.classify("We are renting and the rent went up") == "wohngeld"
    assert gemini.classify("We have two children") == "kindergeld"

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

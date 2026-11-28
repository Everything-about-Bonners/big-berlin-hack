"""Answer quality rules: language, city resolution, registration gating, leaving, multi-part queries, city sites."""
from datetime import date

from app import citydomains, i18n
from app.agent import (
    apply_deadlines,
    clean_queries,
    gate_registration,
    is_leaving,
    is_register_item,
    plan_queries,
    resolve_city,
    situation_key,
)
from app.integrations.tavily import Page
from app.models import ChecklistItem, Situation, Source

REG = Source(title="Anmeldung einer Wohnung", url="https://service.berlin.de/dienstleistung/120686/", as_of="x")
OTHER = Source(title="Krankenversicherung", url="https://www.arbeitsagentur.de/kv", as_of="x")


def _item(id_, title, src=OTHER):
    return ChecklistItem(id=id_, title=title, detail="", due_label="now", sources=[src])


def test_language_check_spots_english_in_other_languages():
    assert not i18n.check_segment("Apply for a residence permit (Aufenthaltserlaubnis)", "uk")
    assert i18n.check_segment("Подайте заяву на дозвіл (Aufenthaltserlaubnis)", "uk")
    assert not i18n.check_segment("If your address is not registered yet: register it first", "de")
    assert i18n.check_segment("Gewerbeanmeldung durchführen und Gebühren bezahlen", "de")
    assert not i18n.check_segment("Register your address", "es")
    assert i18n.check_segment("Book a Bürgeramt appointment", "en")
    assert not i18n.check_segment("now", "de")
    assert i18n.wrong_language(["Unterlagen vorbereiten", "by 12 Dec"], "de") == [1]


def test_code_written_labels_follow_the_answer_language():
    s = Situation(service="anmeldung", language="de", move_in_date="2026-11-20")
    [item] = apply_deadlines([_item("register", "Wohnsitz anmelden", REG)], s, date(2026, 11, 28))
    assert item.due_label == "bis 4. Dezember"
    s = Situation(service="kindergeld", language="uk")
    [item] = apply_deadlines([_item("apply", "Подати заяву")], s, date(2026, 11, 28))
    assert item.due_label == "протягом 6 місяців" and item.detail.startswith("Заднім числом")


def test_city_resolution_prefers_the_current_city_when_leaving():
    s = Situation(service="other", topic="leaving Germany deregistration", current_city="Frankfurt")
    resolve_city(s, "I am leaving Germany for good, I live in Frankfurt")
    assert s.to_city == "Frankfurt" and not s.city_assumed


def test_nationwide_topic_gets_no_assumed_city():
    s = Situation(service="other", topic="citizenship", needs_city=False)
    resolve_city(s)
    assert s.to_city is None and not s.city_assumed
    s = Situation(service="anmeldung")
    resolve_city(s)
    assert s.to_city == "Berlin" and s.city_assumed


def test_registration_step_only_when_needed_and_cites_a_registration_page():
    items = [_item("register", "If your address is not registered yet: register it first", REG),
             _item("insure", "Get health insurance")]
    s = Situation(service="other", topic="health insurance")
    assert [i.id for i in gate_registration(items, s, False, [])] == ["insure"]
    wrong = [_item("register", "Register your address", OTHER)]
    reg_page = Page(title="Anmeldung", url="https://www.leipzig.de/anmeldung", content="", as_of="x")
    [fixed] = gate_registration(wrong, Situation(service="bank_account"), True, [reg_page])
    assert fixed.sources[0].url == reg_page.url
    assert gate_registration(wrong, Situation(service="bank_account"), True, []) == []


def test_deregistration_is_not_a_registration_step():
    assert not is_register_item(_item("deregister", "Deregister your address (Abmeldung)"))
    assert not is_register_item(_item("rundfunk", "Register your apartment for the Rundfunkbeitrag"))
    assert is_register_item(_item("x", "Register your address in Munich"))


def test_leaving_queries_are_german_and_local():
    s = Situation(service="other", topic="leaving Germany", to_city="Frankfurt")
    assert is_leaving(s)
    goal, reg = plan_queries(s, "Frankfurt", "leaving Germany", True, False)
    assert goal[0] == "Abmeldung Wohnsitz Wegzug ins Ausland Frankfurt" and reg is None


def test_multi_part_anmeldung_keeps_the_other_parts():
    s = Situation(service="anmeldung", to_city="Hamburg", parts=["address registration", "tax ID", "health insurance"],
                  search_queries=["Anmeldung Wohnsitz Hamburg", "Steueridentifikationsnummer", "Krankenkasse Arbeit"])
    goal, reg = plan_queries(s, "Hamburg", "job", False, True)
    assert goal == ["Steueridentifikationsnummer", "Krankenkasse Arbeit"] and "Hamburg" in reg
    plain = Situation(service="anmeldung", to_city="Hamburg")
    assert situation_key(s) != situation_key(plain)


def test_garbled_umlauts_are_restored():
    s = Situation(search_queries=["Aufenthaltserlaubnis & 24 AufenthG Ausl(a)nderbeh(o)rde Leipzig"])
    clean_queries(s)
    assert s.search_queries == ["Aufenthaltserlaubnis § 24 AufenthG Ausländerbehörde Leipzig"]


def test_city_site_discovery_only_accepts_the_city_own_domain():
    assert "hansestadt-lueneburg.de" in citydomains.candidates("Lüneburg")
    results = [
        {"url": "https://www.leipzig-tourismus.de/x", "title": "Stadt Leipzig erleben", "content": "Rathaus"},
        {"url": "https://www.leipzig.de/buergerservice", "title": "Bürgerservice - Stadt Leipzig", "content": ""},
    ]
    assert citydomains.verify("Leipzig", results) == ["leipzig.de"]
    assert citydomains.verify("Leipzig", results[:1]) == []


def test_guards_keep_nationwide_topics_free_of_city_and_registration():
    from app.agent import registration_needed
    s = Situation(service="other", topic="German citizenship naturalization", needs_city=True)
    resolve_city(s)
    assert s.to_city is None and not s.city_assumed
    marry = Situation(service="other", topic="marriage in Berlin", to_city="Berlin", needs_registration=True)
    assert registration_needed(marry, False) is False
    moved = Situation(service="other", topic="health insurance", from_country="Poland", needs_registration=True)
    assert registration_needed(moved, False) is True
    s = Situation(service="other", topic="driving licence exchange")
    resolve_city(s)
    assert s.to_city == "Berlin" and s.city_assumed

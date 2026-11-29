import time
from datetime import date
from unittest.mock import ANY, Mock, patch

import pytest

from app.agent import (
    _cache,
    _cache_key,
    _CacheEntry,
    apply_deadlines,
    ask,
    city_domains,
    city_key,
    clear_cache,
    dedupe_sources,
    determine_form_id,
    ensure_demo_items,
    guess_city,
    is_simple_question,
    normalise_url,
    search_plan,
)
from app.config import MissingKey
from app.integrations import stub_data
from app.integrations.tavily import Page
from app.models import AskRequest, ChecklistItem, SearchTransparency, Situation, Source


def test_dedupe_sources_normalises_and_deduplicates():
    items = [
        ChecklistItem(
            id="register",
            title="Register",
            detail="x",
            due_label="within 14 days",
            sources=[
                Source(
                    title="Berlin Anmeldung",
                    url="https://service.berlin.de/dienstleistung/120686",
                    as_of="2026-11-28"
                ),
                Source(
                    title="Berlin Anmeldung 2",
                    url="https://service.berlin.de/dienstleistung/120686/de_plain",
                    as_of="2026-11-28"
                ),
                Source(
                    title="Berlin Anmeldung 3",
                    url="https://service.berlin.de/dienstleistung/120686/standort/122274",
                    as_of="2026-11-28"
                ),
                Source(
                    title="Berlin Anmeldung 4",
                    url="https://service.berlin.de/dienstleistung/120686/standort/122274/uk",
                    as_of="2026-11-28"
                ),
                Source(
                    title="Other source",
                    url="https://gesetze-im-internet.de/bmg/__17.html",
                    as_of="2026-11-28"
                )
            ]
        )
    ]

    deduped = dedupe_sources(items)
    
    assert len(deduped) == 1
    assert len(deduped[0].sources) == 2
    assert deduped[0].sources[0].url == "https://service.berlin.de/dienstleistung/120686/"
    assert deduped[0].sources[0].title == "Berlin Anmeldung"
    assert deduped[0].sources[1].url == "https://gesetze-im-internet.de/bmg/__17.html"


def test_normalise_url():
    base = "https://service.berlin.de/dienstleistung/120686/"
    assert normalise_url(base) == base
    assert normalise_url("https://service.berlin.de/dienstleistung/120686") == base
    assert normalise_url(f"{base}de_plain") == base
    assert normalise_url(f"{base}standort/122274") == base
    assert normalise_url(f"{base}standort/122274/") == base
    assert normalise_url(f"{base}uk") == base
    assert normalise_url(f"{base}standort/122304/uk") == base
    assert normalise_url(f"{base}standort/122304/uk/") == base
    assert normalise_url(f"{base}/uk/standort/122304") == base
    other = "https://gesetze-im-internet.de/bmg/__17.html"
    assert normalise_url(other) == other


def test_apply_deadlines_keeps_logical_order():
    sources = [Source(title="Test", url="http://test.com", as_of="2026-11-28")]
    items = [
        ChecklistItem(id="landlord", title="Landlord", detail="x", due_label="within 14 days", sources=sources),
        ChecklistItem(id="appointment", title="Appointment", detail="x", due_label="now", sources=sources),
        ChecklistItem(id="register", title="Register", detail="x", due_label="placeholder", sources=sources),
        ChecklistItem(id="bring", title="Bring", detail="x", due_label="before appointment", sources=sources),
    ]
    situation = Situation(service="anmeldung", move_in_date="2026-11-20")
    
    sorted_items = apply_deadlines(items, situation, date(2026, 11, 28))
    
    # Steps stay in the order the user must do them (prerequisites first); only the deadline is filled in.
    ids = [item.id for item in sorted_items]
    assert ids == ["landlord", "appointment", "register", "bring"]
    assert next(i for i in sorted_items if i.id == "register").due == "2026-12-04"
    assert next(i for i in sorted_items if i.id == "landlord").due == "2026-12-04"
    assert next(i for i in sorted_items if i.id == "landlord").due_label == "by 4 Dec"


def test_apply_deadlines_ignores_other_services():
    sources = [Source(title="Test", url="http://test.com", as_of="2026-11-28")]
    items = [
        ChecklistItem(id="register", title="Register", detail="x", due_label="placeholder", sources=sources)
    ]
    situation = Situation(service="bank_account", move_in_date="2026-11-20")
    
    sorted_items = apply_deadlines(items, situation, date(2026, 11, 28))
    
    assert sorted_items[0].due is None
    assert sorted_items[0].due_label == "placeholder"


def test_apply_deadlines_timing_rules():
    sources = [Source(title="Test", url="http://test.com", as_of="2026-11-28")]
    items = [
        ChecklistItem(
            id="submit", title="Submit the application", detail="Old detail.", due_label="placeholder", sources=sources
        ),
        ChecklistItem(
            id="other", title="Other step", detail="Other.", due_label="placeholder", sources=sources
        )
    ]
    
    # Wohngeld
    sit = Situation(service="wohngeld")
    result = apply_deadlines([i.model_copy() for i in items], sit, date(2026, 11, 28))
    assert result[0].due_label == "this month"
    assert result[0].detail == "paid only from the month you apply (not retroactively). Old detail."
    assert result[1].due_label == "placeholder"
    
    # Kindergeld
    sit = Situation(service="kindergeld")
    result = apply_deadlines([i.model_copy() for i in items], sit, date(2026, 11, 28))
    assert result[0].due_label == "within 6 months"
    assert result[0].detail == "paid retroactively only 6 months before the month the application arrives. Old detail."
    
    # Elterngeld
    sit = Situation(service="other", topic="I need Elterngeld")
    result = apply_deadlines([i.model_copy() for i in items], sit, date(2026, 11, 28))
    assert result[0].due_label == "within 3 months"
    assert result[0].detail == "paid retroactively at most 3 months before application. Old detail."
    
    # Kinderzuschlag
    sit = Situation(service="other", topic="Kinderzuschlag needed")
    result = apply_deadlines([i.model_copy() for i in items], sit, date(2026, 11, 28))
    assert result[0].due_label == "this month"
    assert result[0].detail == "paid from the month of application, granted for 6 months. Old detail."


def test_determine_form_id():
    assert determine_form_id("Berlin", "anmeldung") == "berlin-anmeldung"
    assert determine_form_id("Berlin", "kg1") == "kg1"
    assert determine_form_id("Munich", "kg1") == "kg1"
    assert determine_form_id("Munich", "anmeldung") == "not-supported"
    assert determine_form_id("Berlin", "other", topic="kindergeld") == "kg1"
    assert determine_form_id("Berlin", "other", message="I need wohngeld") == "wohngeld-be"
    assert determine_form_id("Köln", "wohngeld") == "wohngeld-nw"


@patch("app.agent.tavily")
@patch("app.agent.gemini")
@patch("app.agent.clickhouse")
@patch("app.agent.get_city_documents")
def test_ask_berlin_anmeldung(mock_get_city_documents, mock_clickhouse, mock_gemini, mock_tavily):
    mock_gemini.understand.return_value = Situation(service="anmeldung", to_city="Berlin")
    mock_get_city_documents.return_value = []
    mock_tavily.search_official.return_value = []
    mock_gemini.map_fields.return_value = {}
    mock_gemini.write_checklist.return_value = ("You moved from Bonn to Berlin...", [])
    mock_clickhouse.create_case.return_value = "case123"
    mock_gemini.mode.return_value = "stub"
    mock_gemini.MAX_PAGES = 4
    mock_tavily.mode.return_value = "stub"
    mock_clickhouse.mode.return_value = "stub"
    
    req = AskRequest(message="I moved from Bonn to Berlin. How do I register?")
    resp = ask(req, date(2026, 11, 28))
    
    assert resp.form_id == "berlin-anmeldung"
    assert "official registration form" not in resp.answer
    mock_tavily.search_official.assert_called_with(
        "Anmeldung Wohnung Berlin Bürgeramt Unterlagen Frist offizielle Seite", domains=city_domains("Berlin")
    )
    mock_get_city_documents.assert_called_with("Berlin", "anmeldung")


@patch("app.agent.tavily")
@patch("app.agent.gemini")
@patch("app.agent.clickhouse")
@patch("app.agent.get_city_documents")
def test_ask_munich_anmeldung(mock_get_city_documents, mock_clickhouse, mock_gemini, mock_tavily):
    mock_gemini.understand.return_value = Situation(service="anmeldung", to_city="Munich")
    mock_get_city_documents.return_value = []
    mock_tavily.search_official.return_value = []
    mock_gemini.map_fields.return_value = {}
    mock_gemini.write_checklist.return_value = ("You moved from Berlin to Munich...", [])
    mock_clickhouse.create_case.return_value = "case456"
    mock_gemini.mode.return_value = "stub"
    mock_gemini.MAX_PAGES = 4
    mock_tavily.mode.return_value = "stub"
    mock_clickhouse.mode.return_value = "stub"
    
    req = AskRequest(message="I moved from Berlin to Munich. How do I register?")
    resp = ask(req, date(2026, 11, 28))
    
    assert resp.form_id == "not-supported"
    assert "we don't have München's official registration form yet" in resp.answer
    assert "stadt.muenchen.de" in resp.answer
    assert "service.berlin.de" not in resp.answer
    assert not any("service.berlin.de" in s.url for item in resp.checklist for s in item.sources)
    mock_tavily.search_official.assert_called_with(
        "Anmeldung Wohnung München Bürgeramt Unterlagen Frist offizielle Seite", domains=city_domains("Munich")
    )
    mock_get_city_documents.assert_called_with("Munich", "anmeldung")


@patch("app.agent.tavily")
@patch("app.agent.gemini")
@patch("app.agent.clickhouse")
@patch("app.agent.get_city_documents")
def test_ask_munich_anmeldung_ukrainian_query(mock_get_city_documents, mock_clickhouse, mock_gemini, mock_tavily):
    ukrainian_q = "Як швидко мені потрібно зареєструватися після переїзду до Мюнхена? Чи можу я зробити це онлайн?"
    assert city_key(guess_city(ukrainian_q)) == "münchen"
    assert "stadt.muenchen.de" in city_domains("Мюнхена")
    assert "service.berlin.de" not in city_domains("Мюнхена")

    munich_page = Page(title="Anmeldung einer Wohnung", url="https://stadt.muenchen.de/service/info/anmeldung/1063468/",
                       content="Online-Anmeldung möglich.", as_of="2026-11-28")
    mock_gemini.understand.return_value = Situation(service="anmeldung", to_city="Munich", language="uk")
    mock_get_city_documents.return_value = []
    mock_tavily.search_official.return_value = [munich_page]
    mock_gemini.write_checklist.return_value = (
        "Зареєструйтеся протягом 14 днів.",
        [ChecklistItem(
            id="register", title="Anmeldung in München", detail="Online möglich",
            due_label="within 14 days",
            sources=[Source(title="Stadt München", url=munich_page.url, as_of="2026-11-28")]
        )]
    )
    mock_clickhouse.create_case.return_value = "case_uk123"
    mock_gemini.mode.return_value = "stub"
    mock_gemini.MAX_PAGES = 4
    mock_tavily.mode.return_value = "stub"
    mock_clickhouse.mode.return_value = "stub"

    req = AskRequest(message=ukrainian_q)
    resp = ask(req, date(2026, 11, 28))

    assert resp.form_id == "not-supported"
    assert "stadt.muenchen.de" in resp.answer
    assert "service.berlin.de" not in resp.answer
    assert all("service.berlin.de" not in s.url for item in resp.checklist for s in item.sources)
    assert any("stadt.muenchen.de" in s.url for item in resp.checklist for s in item.sources)


@patch("app.agent.tavily")
@patch("app.agent.gemini")
@patch("app.agent.clickhouse")
@patch("app.agent.get_city_documents")
def test_ask_cologne_anmeldung_no_berlin_sources(mock_get_city_documents, mock_clickhouse, mock_gemini, mock_tavily):
    from app.integrations import gemini
    from app.integrations.tavily import Page

    mock_gemini.understand.return_value = Situation(service="anmeldung", to_city="Köln")
    mock_get_city_documents.return_value = []
    koeln_page = Page(
        title="Anmeldung einer Wohnung - Stadt Köln",
        url="https://www.stadt-koeln.de/service/produkt/wohnsitzanmeldung",
        content="Anmeldung in Köln innerhalb von 14 Tagen.",
        as_of="2026-11-28",
    )
    mock_tavily.search_official.return_value = [koeln_page]
    mock_gemini.write_checklist.side_effect = gemini.write_checklist
    mock_clickhouse.create_case.return_value = "case_cologne"
    mock_gemini.mode.return_value = "stub"
    mock_gemini.MAX_PAGES = 4
    mock_tavily.mode.return_value = "stub"
    mock_clickhouse.mode.return_value = "stub"

    msg = (
        "Köln'de yeni bir eve taşındım ama ev sahibi onayı "
        "(Wohnungsgeberbestätigung) yok. İkametgahımı nasıl alabilirim?"
    )
    req = AskRequest(message=msg)
    resp = ask(req, date(2026, 11, 28))

    assert resp.situation.to_city == "Köln"
    all_sources = [s.url for item in resp.checklist for s in item.sources]
    assert len(all_sources) > 0
    assert not any("service.berlin.de" in url for url in all_sources)
    assert any("stadt-koeln.de" in url for url in all_sources)


@patch("app.agent.tavily")
@patch("app.agent.gemini")
@patch("app.agent.clickhouse")
@patch("app.agent.get_city_documents")
def test_ask_uses_local_data_when_available(mock_get_city_documents, mock_clickhouse, mock_gemini, mock_tavily):
    mock_page = Mock(url="http://mock-bank.com")
    mock_reg_page = Mock(url="http://mock-reg.com")
    
    mock_gemini.understand.return_value = Situation(service="bank_account", to_city="Berlin")
    mock_get_city_documents.side_effect = lambda city, srv: [mock_page] if srv == "bank_account" else [mock_reg_page]
    mock_gemini.map_fields.return_value = {}
    mock_gemini.write_checklist.return_value = ("Bank account checklist...", [])
    mock_clickhouse.create_case.return_value = "case789"
    mock_gemini.mode.return_value = "stub"
    mock_gemini.MAX_PAGES = 4
    mock_tavily.mode.return_value = "stub"
    mock_clickhouse.mode.return_value = "stub"
    
    req = AskRequest(message="I need a bank account")
    resp = ask(req, date(2026, 11, 28))
    
    mock_tavily.search_official.assert_not_called()
    assert resp.form_id == "not-supported"
    mock_gemini.write_checklist.assert_called_with(
        mock_gemini.understand.return_value, [mock_page, mock_reg_page], question="I need a bank account", timeout=ANY,
        registration=True, leaving=False, max_pages=4
    )


LIVE = [Page(title="Anmeldung einer Wohnung", url="https://service.berlin.de/dienstleistung/120686/",
             content="x", as_of="2026-11-27")]


def _gemini_item(id_, title, detail, url="https://service.berlin.de/dienstleistung/120686/"):
    return ChecklistItem(id=id_, title=title, detail=detail, due_label="now",
                         sources=[Source(title="t", url=url, as_of="2026-11-27")])


def test_ensure_demo_items_reported_run_has_no_duplicates():
    # The QA run: Gemini returned register, landlord and a combined "prepare" item.
    items = [
        _gemini_item("register", "Register", "Within 14 days."),
        _gemini_item("landlord", "Landlord confirmation", "Get the Wohnungsgeberbestaetigung."),
        _gemini_item("prepare", "Prepare", "Prepare your documents and book an appointment."),
    ]
    out = ensure_demo_items(items, Situation(service="anmeldung"), LIVE)

    assert sorted(i.id for i in out) == ["appointment", "bring", "landlord", "register"]
    appt = next(i for i in out if i.id == "appointment")
    assert [s.url for s in appt.sources] == ["https://service.berlin.de/terminvereinbarung/"]


def test_ensure_demo_items_uses_checked_sources_and_wording():
    out = ensure_demo_items([], Situation(service="anmeldung"), LIVE)

    by_id = {i.id: i for i in out}
    assert set(by_id) == {"register", "appointment", "bring", "landlord"}
    # as_of is when the page was checked, never "today"
    reg_src = by_id["register"].sources[0]
    assert reg_src.url == LIVE[0].url and reg_src.as_of == "2026-11-27"
    assert by_id["appointment"].sources[0].as_of == stub_data.AS_OF
    assert "in person" not in by_id["register"].detail
    assert "passport" in by_id["bring"].title.lower()


def test_ensure_demo_items_replaces_bring_without_passport_and_keeps_others():
    items = [
        _gemini_item("register", "Register", "x"),
        _gemini_item("appointment", "Book an appointment", "Online."),
        _gemini_item("bring", "Bring documents", "Bring proof of identity"),
        _gemini_item("tv", "Register for the broadcasting fee", "Rundfunkbeitrag."),
        _gemini_item("landlord", "Landlord", "x"),
    ]
    out = ensure_demo_items(items, Situation(service="anmeldung"), LIVE)

    assert [i.id for i in out] == ["register", "appointment", "bring", "tv", "landlord"]
    assert "passport" in next(i for i in out if i.id == "bring").title.lower()



def test_ensure_demo_items_ignores_other_services():
    items = [_gemini_item("x", "Open a Basiskonto", "Bring your passport.")]
    assert ensure_demo_items(items, Situation(service="bank_account"), LIVE) == items


def test_ensure_demo_items_ignores_other_cities():
    items = [_gemini_item("x", "Anmeldung München", "Bring your documents.")]
    assert ensure_demo_items(items, Situation(service="anmeldung", to_city="München"), LIVE) == items
    assert ensure_demo_items(items, Situation(service="anmeldung", to_city="Leipzig"), LIVE) == items
    assert ensure_demo_items(items, Situation(service="anmeldung", to_city="Köln"), LIVE) == items
    assert ensure_demo_items(items, Situation(service="anmeldung", to_city="Cologne"), LIVE) == items
    assert ensure_demo_items(items, Situation(service="anmeldung", to_city="Munich"), LIVE) == items


def test_is_simple_question_identifies_patterns():
    assert is_simple_question("I moved from Bonn to Berlin. How do I register?")
    assert is_simple_question("How do I register in Berlin?")
    assert is_simple_question("how can i register?")
    assert is_simple_question("Anmeldung Unterlagen")
    assert is_simple_question("How to apply for Kindergeld?")
    assert is_simple_question("I need Wohngeld for my apartment")
    assert is_simple_question("How do I open a bank account?")
    assert is_simple_question("Bankkonto eröffnen")
    # Non-simple / irrelevant queries
    assert not is_simple_question("Give me a recipe for chocolate cake")
    assert not is_simple_question("What is the weather today?")
    assert not is_simple_question("")
    assert not is_simple_question("a" * 250)


def test_cache_key_normalization():
    k1 = _cache_key("I moved from Bonn to Berlin. How do I register?")
    k2 = _cache_key("  i moved from bonn to berlin. how do i register?  ")
    k3 = _cache_key("i moved from bonn to berlin how do i register")
    assert k1 == k2 == k3

    k_other = _cache_key("I moved from Munich to Berlin. How do I register?")
    assert k1 != k_other


@patch("app.agent.tavily")
@patch("app.agent.gemini")
@patch("app.agent.clickhouse")
@patch("app.agent.get_city_documents")
def test_ask_caches_repeated_simple_questions(mock_get_city_documents, mock_clickhouse, mock_gemini, mock_tavily):
    clear_cache()
    mock_gemini.mode.return_value = "live"
    mock_tavily.mode.return_value = "live"
    mock_clickhouse.mode.return_value = "stub"
    mock_gemini.understand.return_value = Situation(service="anmeldung", from_city="Bonn", to_city="Berlin")
    mock_get_city_documents.return_value = []
    page = Page(
        title="Anmeldung",
        url="https://service.berlin.de/dienstleistung/120686/",
        content="Info",
        as_of="2026-11-20",
    )
    mock_tavily.search_official.return_value = [page]
    mock_gemini.map_fields.return_value = {}
    mock_gemini.write_checklist.return_value = (
        "Checklist for your move to Berlin",
        [
            ChecklistItem(
                id="register",
                title="Register your new address (Anmeldung)",
                detail="Within 14 days",
                due_label="within 14 days",
                sources=[
                    Source(
                        title="Anmeldung",
                        url="https://service.berlin.de/dienstleistung/120686/",
                        as_of="2026-11-20",
                    )
                ],
            )
        ],
    )
    mock_clickhouse.create_case.side_effect = ["case-1", "case-2", "case-3"]

    # First call: live pipeline runs
    req1 = AskRequest(message="I moved from Bonn to Berlin. How do I register?", move_in_date="2026-11-20")
    resp1 = ask(req1, today=date(2026, 11, 28))

    assert mock_gemini.understand.call_count == 1
    assert mock_gemini.write_checklist.call_count == 1
    assert resp1.case_id == "case-1"
    assert resp1.mode["gemini"] == "live"
    assert resp1.mode["tavily"] == "live"

    reg1 = next(i for i in resp1.checklist if i.id == "register")
    assert reg1.due == "2026-12-04"
    assert reg1.sources[0].as_of == "2026-11-20"

    # Second call: repeated simple question with new move_in_date and today
    req2 = AskRequest(message="  i moved from bonn to berlin. how do i register?  ", move_in_date="2026-11-25")
    resp2 = ask(req2, today=date(2026, 11, 29))

    # Gemini and Tavily should NOT be called again
    assert mock_gemini.understand.call_count == 1
    assert mock_gemini.write_checklist.call_count == 1
    assert resp2.case_id == "case-2"
    assert resp2.mode["gemini"] == "cached"
    assert resp2.mode["tavily"] == "cached"

    # Due date is dynamically computed for the new date: 25 Nov + 14 days = 9 Dec
    reg2 = next(i for i in resp2.checklist if i.id == "register")
    assert reg2.due == "2026-12-09"
    # Source as_of is preserved from original fetch, not faked
    assert reg2.sources[0].as_of == "2026-11-20"

    # Clear cache -> third call should run the live pipeline again
    clear_cache()
    resp3 = ask(req1, today=date(2026, 11, 28))
    assert mock_gemini.understand.call_count == 2
    assert resp3.case_id == "case-3"
    assert resp3.mode["gemini"] == "live"


@patch("app.agent.tavily")
@patch("app.agent.gemini")
@patch("app.agent.clickhouse")
@patch("app.agent.get_city_documents")
def test_ask_cache_respects_ttl(mock_get_city_documents, mock_clickhouse, mock_gemini, mock_tavily, monkeypatch):
    clear_cache()
    mock_gemini.mode.return_value = "live"
    mock_tavily.mode.return_value = "live"
    mock_clickhouse.mode.return_value = "stub"
    mock_gemini.understand.return_value = Situation(service="anmeldung", to_city="Berlin")
    mock_get_city_documents.return_value = []
    page = Page(
        title="Anmeldung",
        url="https://service.berlin.de/dienstleistung/120686/",
        content="Info",
        as_of="2026-11-20",
    )
    mock_tavily.search_official.return_value = [page]
    mock_gemini.map_fields.return_value = {}
    mock_gemini.write_checklist.return_value = (
        "Checklist",
        [
            ChecklistItem(
                id="register",
                title="Register",
                detail="x",
                due_label="now",
                sources=[
                    Source(
                        title="Anmeldung",
                        url="https://service.berlin.de/dienstleistung/120686/",
                        as_of="2026-11-20",
                    )
                ],
            )
        ],
    )
    mock_clickhouse.create_case.return_value = "c1"

    req = AskRequest(message="I moved to Berlin. How do I register?")
    ask(req, today=date(2026, 11, 28))
    assert mock_gemini.understand.call_count == 1

    # Within TTL: cached
    ask(req, today=date(2026, 11, 28))
    assert mock_gemini.understand.call_count == 1

    # Advance time beyond TTL
    monkeypatch.setattr("app.agent.CACHE_TTL_S", 10.0)
    key = _cache_key(req.message)
    _cache[key].created_at -= 100.0

    ask(req, today=date(2026, 11, 28))
    assert mock_gemini.understand.call_count == 2
    clear_cache()


def test_cache_hit_fails_loudly_when_stubs_disabled(monkeypatch):
    clear_cache()
    key = _cache_key("I moved to Berlin. How do I register?")
    _cache[key] = _CacheEntry(
        situation=Situation(service="anmeldung", to_city="Berlin"),
        summary="Cached summary",
        items=[],
        form_id="berlin-anmeldung",
        created_at=time.monotonic(),
    )
    monkeypatch.setenv("AMTSHELFER_ALLOW_STUBS", "0")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    req = AskRequest(message="I moved to Berlin. How do I register?")
    with pytest.raises(MissingKey) as exc:
        ask(req)
    assert "GEMINI_API_KEY" in str(exc.value)
    clear_cache()


@patch("app.agent.tavily")
@patch("app.agent.gemini")
@patch("app.agent.clickhouse")
@patch("app.agent.get_city_documents")
def test_ask_assumes_berlin_if_no_city_specified(mock_get_city_documents, mock_clickhouse, mock_gemini, mock_tavily):
    # If the user does not specify a city, gemini.understand returns to_city=None
    mock_gemini.understand.return_value = Situation(service="anmeldung", to_city=None)
    mock_get_city_documents.return_value = []
    mock_tavily.search_official.return_value = []
    mock_gemini.map_fields.return_value = {}
    mock_gemini.write_checklist.return_value = ("You must register...", [])
    mock_clickhouse.create_case.return_value = "case123"
    mock_gemini.mode.return_value = "stub"
    mock_gemini.MAX_PAGES = 4
    mock_tavily.mode.return_value = "stub"
    mock_clickhouse.mode.return_value = "stub"
    
    req = AskRequest(message="How do I register?")
    resp = ask(req, date(2026, 11, 28))
    
    assert resp.situation.to_city == "Berlin"
    assert resp.situation.city_assumed is True
    assert "I assumed Berlin. Tell me your city for local rules." in resp.answer


@patch("app.agent.tavily")
@patch("app.agent.gemini")
@patch("app.agent.clickhouse")
@patch("app.agent.get_city_documents")
def test_ask_uses_guessed_city_when_gemini_returns_no_city(
    mock_get_city_documents, mock_clickhouse, mock_gemini, mock_tavily
):
    mock_gemini.understand.return_value = Situation(service="anmeldung", to_city=None)
    mock_get_city_documents.return_value = []
    mock_tavily.search_official.return_value = []
    mock_gemini.map_fields.return_value = {}
    mock_gemini.write_checklist.return_value = ("You must register...", [])
    mock_clickhouse.create_case.return_value = "case123"
    mock_gemini.mode.return_value = "stub"
    mock_gemini.MAX_PAGES = 4
    mock_tavily.mode.return_value = "stub"
    mock_clickhouse.mode.return_value = "stub"
    
    req = AskRequest(message="How do I register in Cologne?")
    resp = ask(req, date(2026, 11, 28))
    
    assert resp.situation.to_city == "Cologne"
    assert city_key(resp.situation.to_city) == "köln"
    assert not resp.situation.city_assumed


@patch("app.agent.tavily")
@patch("app.agent.gemini")
@patch("app.agent.clickhouse")
@patch("app.agent.get_city_documents")
def test_ask_filters_mixed_state_pages(mock_get_city_documents, mock_clickhouse, mock_gemini, mock_tavily):
    mock_get_city_documents.return_value = None
    mock_clickhouse.mode.return_value = "stub"
    mock_clickhouse.create_case.return_value = "case123"

    page_berlin = Page(title="Berlin", url="https://service.berlin.de/wohngeld", content="", as_of="2026-11-28")
    page_sh = Page(title="SH", url="https://zufish.schleswig-holstein.de/wohngeld", content="", as_of="2026-11-28")
    page_bb = Page(title="BB", url="https://mil.brandenburg.de/wohngeld", content="", as_of="2026-11-28")
    page_fed = Page(title="Federal", url="https://bmfsfj.de/wohngeld", content="", as_of="2026-11-28")
    page_schwedt = Page(title="Schwedt", url="https://schwedt.eu/wohngeld", content="", as_of="2026-11-28")

    mock_gemini.understand.return_value = Situation(service="wohngeld", from_city="Bonn", to_city="Berlin", people=1)
    mock_gemini.mode.return_value = "stub"
    mock_gemini.MAX_PAGES = 4
    mock_gemini.map_fields.return_value = {}
    mock_gemini.write_checklist.return_value = ("Summary", [
        ChecklistItem(
            id="wg1", title="Apply", detail="...", due=None, due_label="none",
            sources=[Source(title="Berlin", url="https://service.berlin.de/w", as_of="2026-11-28")]
        )
    ])

    mock_tavily.mode.return_value = "live"
    def mock_search(query, domains=None):
        if "Berlin" in query:
            return [page_berlin, page_fed]
        return [page_sh, page_bb, page_schwedt]

    mock_tavily.search_official.side_effect = mock_search

    req = AskRequest(message="My rent is too high. Can I get housing benefit?")
    ask(req)

    assert mock_tavily.search_official.call_count >= 2

    args, kwargs = mock_gemini.write_checklist.call_args
    passed_pages = args[1]
    urls = {p.url for p in passed_pages}
    assert "https://zufish.schleswig-holstein.de/wohngeld" not in urls
    assert "https://mil.brandenburg.de/wohngeld" not in urls
    assert "https://schwedt.eu/wohngeld" not in urls
    assert "https://service.berlin.de/wohngeld/" in urls
    assert "https://bmfsfj.de/wohngeld" in urls


@patch("app.agent.tavily")
@patch("app.agent.gemini")
@patch("app.agent.clickhouse")
@patch("app.agent.get_city_documents")
def test_ask_search_transparency_populated_and_cached(
    mock_get_city_documents, mock_clickhouse, mock_gemini, mock_tavily
):
    clear_cache()
    mock_get_city_documents.return_value = None
    mock_clickhouse.mode.return_value = "stub"
    mock_clickhouse.create_case.return_value = "case_st_123"

    url = "https://service.berlin.de/dienstleistung/120686/"
    page_berlin = Page(title="Anmeldung Berlin", url=url, content="", as_of="2026-11-28")
    mock_gemini.understand.return_value = Situation(service="anmeldung", from_city="Bonn", to_city="Berlin", people=1)
    mock_gemini.mode.return_value = "live"
    mock_gemini.MAX_PAGES = 4
    mock_gemini.write_checklist.return_value = ("Checklist summary", [
        ChecklistItem(
            id="reg", title="Register", detail="...", due=None, due_label="none",
            sources=[Source(title="Anmeldung Berlin", url=url, as_of="2026-11-28")]
        )
    ])
    mock_tavily.mode.return_value = "live"
    mock_tavily.search_official.return_value = [page_berlin]

    req = AskRequest(message="I moved to Berlin. How do I register?")
    resp = ask(req)

    assert resp.search_transparency is not None
    assert len(resp.search_transparency) >= 1
    st = resp.search_transparency[0]
    assert isinstance(st, SearchTransparency)
    assert "Anmeldung" in st.query or "Berlin" in st.query
    assert len(st.pages) == 1
    assert st.pages[0].url == "https://service.berlin.de/dienstleistung/120686/"

    # Second call should be served from cache and preserve search_transparency
    cached_resp = ask(req)
    assert cached_resp.mode["gemini"] == "cached"
    assert cached_resp.search_transparency is not None
    assert len(cached_resp.search_transparency) == len(resp.search_transparency)
    assert cached_resp.search_transparency[0].query == st.query
    assert cached_resp.search_transparency[0].pages[0].url == st.pages[0].url


def test_search_plan_includes_city():
    plan_kg = search_plan("kindergeld", "Leipzig", "kindergeld")
    assert any("Leipzig" in q for q in plan_kg)
    assert plan_kg[0] == "Kindergeld beantragen Neugeborene Geburt Familienkasse Voraussetzungen Leipzig"

    plan_wohngeld = search_plan("wohngeld", "Hamburg", "wohngeld")
    assert any("Hamburg" in q for q in plan_wohngeld)

    plan_bank = search_plan("bank_account", "Frankfurt", "bank account")
    assert any("Frankfurt" in q for q in plan_bank)


def test_search_plan():
    # anmeldung
    q = search_plan("anmeldung", "Berlin", "I moved")
    assert q == ["Anmeldung Wohnung Berlin Bürgeramt Unterlagen Frist offizielle Seite"]

    # bank_account (regular)
    q = search_plan("bank_account", "Berlin", "I want to open a bank account")
    assert "Basiskonto" in q[0]
    assert len(q) == 2

    # bank_account (blocked account)
    q = search_plan("bank_account", "Leipzig", "I need a blocked account")
    assert "Sperrkonto" in q[0]
    assert "Leipzig" not in q[0] # it uses the fixed query for sperrkonto
    assert len(q) == 2

    q = search_plan("bank_account", "Leipzig", "I need to open a blocked bank account")
    assert "Sperrkonto" in q[0]

    q = search_plan("bank_account", "Berlin", "Sperrkonto eröffnen")
    assert "Sperrkonto" in q[0]


def test_ask_leipzig_blocked_bank_account():
    msg = "I am a student in Leipzig and I need to open a blocked bank account. Where can I do that?"
    req = AskRequest(message=msg)
    resp = ask(req, date(2026, 11, 28))

    assert resp.situation.service == "bank_account"
    assert resp.situation.to_city == "Leipzig"
    assert any("auswaertiges-amt.de" in s.url for item in resp.checklist for s in item.sources)
    assert any(s.official for item in resp.checklist for s in item.sources if "auswaertiges-amt.de" in s.url)
    assert any("sperrkonto" in item.title.lower() or "blocked account" in item.title.lower() for item in resp.checklist)
    assert resp.search_transparency is not None
    assert any("Sperrkonto" in t.query for t in resp.search_transparency)
    assert any(
        "auswaertiges-amt.de" in p.url
        for t in resp.search_transparency
        for p in t.pages
    )




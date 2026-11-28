import httpx
from fastapi import HTTPException

from app.integrations import gemini
from app.integrations.tavily import Page
from app.models import Situation


def _mock_reply(text):
    class MockResponse:
        status_code = 200
        def raise_for_status(self): pass
        def json(self):
            return {"candidates": [{"content": {"parts": [{"text": text}]}}]}
    return MockResponse()


def test_understand_payload_schema(monkeypatch):
    monkeypatch.setattr(gemini, "IMPLEMENTED", True)
    monkeypatch.setenv("GEMINI_API_KEY", "test_key")
    calls = []

    def mock_post(url, *args, **kwargs):
        calls.append((url, kwargs))
        return _mock_reply('{"service": "kindergeld", "topic": "baby", '
                           '"from_city": "Munich", "to_city": "Berlin", "people": 1, '
                           '"language": "en"}')

    monkeypatch.setattr(httpx.Client, "post", mock_post)

    result = gemini.understand("I have a baby, moving from Munich to Berlin")
    assert result.service == "kindergeld"
    assert result.from_city == "Munich"
    assert result.to_city == "Berlin"

    url, kwargs = calls[0]
    schema = kwargs["json"]["generationConfig"]["responseSchema"]
    assert "kindergeld" in schema["properties"]["service"]["enum"]
    assert "wohngeld" in schema["properties"]["service"]["enum"]
    
    instruction = kwargs["json"]["systemInstruction"]["parts"][0]["text"]
    assert "kindergeld" in instruction
    assert "wohngeld" in instruction
    assert "from_city and to_city" in instruction

def test_map_fields_filters_sensitive_keys(monkeypatch):
    monkeypatch.setattr(gemini, "IMPLEMENTED", True)
    monkeypatch.setenv("GEMINI_API_KEY", "test_key")
    calls = []

    def mock_post(self, url, *args, **kwargs):
        calls.append((url, kwargs))
        return _mock_reply('{"family_name": "Koval", "id_number": "12345"}')

    monkeypatch.setattr(httpx.Client, "post", mock_post)

    result = gemini.map_fields("my son Mark", "berlin-anmeldung")
    assert "family_name" in result
    assert "id_number" not in result  # dropped from the reply

    url, kwargs = calls[0]
    prompt = kwargs["json"]["contents"][0]["parts"][0]["text"]
    for forbidden in ("id_number", "religion", "signature"):
        assert forbidden not in prompt  # never sent to the LLM
    assert "key=" not in url and "test_key" not in url
    assert kwargs["headers"]["x-goog-api-key"] == "test_key"


def test_map_fields_error_does_not_leak_key(monkeypatch):
    monkeypatch.setattr(gemini, "IMPLEMENTED", True)
    monkeypatch.setenv("GEMINI_API_KEY", "secret_test_key")

    def mock_post(self, url, *args, **kwargs):
        req = httpx.Request("POST", url + "?key=secret_test_key")
        resp = httpx.Response(429, request=req)
        resp.raise_for_status()

    monkeypatch.setattr(httpx.Client, "post", mock_post)

    result = gemini.map_fields("hello", "berlin-anmeldung")
    assert result == {}


def test_get_amtshelfer_rules_loads_file():
    """Verify that docs/amtshelfer.md is correctly read without crashing."""
    gemini._get_amtshelfer_rules.cache_clear()
    rules = gemini._get_amtshelfer_rules()
    assert rules is not None
    assert isinstance(rules, str)
    assert len(rules.strip()) > 0


def test_answer_followup_degrades_gracefully_on_timeout(monkeypatch):
    monkeypatch.setattr(gemini, "IMPLEMENTED", True)
    monkeypatch.setenv("GEMINI_API_KEY", "test_key")

    def mock_call_gemini(*args, **kwargs):
        raise HTTPException(status_code=503, detail="Gemini API timeout")

    monkeypatch.setattr(gemini, "_call_gemini", mock_call_gemini)

    pages = [
        Page(
            title="Wohnung anmelden",
            url="https://service.berlin.de/dienstleistung/120686/",
            content="Anmeldung information",
            as_of="2026-11-28",
        )
    ]
    situation = Situation(service="anmeldung", to_city="Berlin")

    ans, sources = gemini.answer_followup(situation, "What documents do I need?", pages)
    assert "stub answer" in ans.lower()
    assert len(sources) == 1
    assert "/dienstleistung/120686" in sources[0].url


def test_call_gemini_fast_routes_to_fast_model(monkeypatch):
    called_models = []

    def mock_call_model(key, payload, model, timeout):
        called_models.append((model, timeout))
        return {"result": "ok"}

    monkeypatch.setattr(gemini, "_call_model", mock_call_model)

    res = gemini._call_gemini("key", {}, budget=15.0, fast=True)
    assert res == {"result": "ok"}
    assert len(called_models) == 1
    assert called_models[0][0] == gemini.MODEL
    assert called_models[0][0] == "gemini-3.5-flash"
    assert 14.0 < called_models[0][1] <= 15.0


def test_call_gemini_fallback_on_failure(monkeypatch):
    called_models = []

    def mock_call_model(key, payload, model, timeout):
        called_models.append(model)
        if model == gemini.MODEL:
            raise HTTPException(status_code=503, detail="overloaded")
        return {"result": "ok_from_fallback"}

    monkeypatch.setattr(gemini, "_call_model", mock_call_model)

    res = gemini._call_gemini("key", {}, budget=25.0, fast=False)
    assert res == {"result": "ok_from_fallback"}
    assert called_models == [gemini.MODEL, gemini.FALLBACK_MODEL]
    assert called_models == ["gemini-3.5-flash", "gemini-3.8-flash"]


def test_answer_followup_short_query_uses_fast_path(monkeypatch):
    monkeypatch.setattr(gemini, "IMPLEMENTED", True)
    monkeypatch.setenv("GEMINI_API_KEY", "test_key")

    fast_flags = []

    def mock_call_gemini(key, payload, budget=25.0, fast=False):
        fast_flags.append((fast, budget))
        return {"answer": "Short answer", "source_urls": []}

    monkeypatch.setattr(gemini, "_call_gemini", mock_call_gemini)

    pages = [Page(title="T", url="https://service.berlin.de/1", content="C", as_of="2026-11-28")]
    situation = Situation(service="anmeldung", to_city="Berlin")

    ans, sources = gemini.answer_followup(situation, "Short question?", pages)
    assert ans == "Short answer"
    assert fast_flags == [(True, 15.0)]


def test_rundfunkbeitrag_amtshelfer_and_prompt_rules():
    gemini._get_amtshelfer_rules.cache_clear()
    rules = gemini._get_amtshelfer_rules()
    assert "paid per household" in rules or "pro Wohnung" in rules
    assert "flatmate" in rules.lower()

    assert "Rundfunkbeitrag" in gemini._CHECKLIST_RULES
    assert "paid per household" in gemini._CHECKLIST_RULES


def test_rundfunkbeitrag_generic_checklist_fallback():
    pages = [
        Page(
            title="Rundfunkbeitrag",
            url="https://service.rundfunkbeitrag.de",
            content="Info",
            as_of="2026-11-28",
        )
    ]
    situation = Situation(service="other", topic="Rundfunkbeitrag WG flatmate", to_city="Berlin")
    summary, items = gemini._generic_checklist(situation, pages)
    assert "per household" in summary
    assert "flatmate" in summary


def test_answer_followup_includes_context(monkeypatch):
    monkeypatch.setattr(gemini, "IMPLEMENTED", True)
    monkeypatch.setenv("GEMINI_API_KEY", "test_key")

    captured_prompt = []

    def mock_call_gemini(key, payload, budget=25.0, fast=False, models=None):
        captured_prompt.append(payload["contents"][0]["parts"][0]["text"])
        return {"answer": "Context answer", "source_urls": []}

    monkeypatch.setattr(gemini, "_call_gemini", mock_call_gemini)

    pages = []
    situation = Situation(service="anmeldung", to_city="Berlin")

    gemini.answer_followup(situation, "Hello?", pages, context="checklist pane")
    assert len(captured_prompt) == 1
    assert "The user is currently viewing: checklist pane" in captured_prompt[0]

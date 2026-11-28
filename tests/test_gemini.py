import httpx
import pytest

from app.integrations import gemini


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

    def mock_post(url, *args, **kwargs):
        calls.append((url, kwargs))
        return _mock_reply('{"family_name": "Koval", "id_number": "12345"}')

    monkeypatch.setattr(httpx, "post", mock_post)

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

    def mock_post(url, *args, **kwargs):
        req = httpx.Request("POST", url + "?key=secret_test_key")
        resp = httpx.Response(429, request=req)
        resp.raise_for_status()

    monkeypatch.setattr(httpx, "post", mock_post)

    with pytest.raises(RuntimeError) as exc:
        gemini.map_fields("hello", "berlin-anmeldung")
    assert "secret_test_key" not in str(exc.value)
    assert "429" in str(exc.value)
    assert exc.value.__cause__ is None


def test_get_amtshelfer_rules_loads_file():
    """Verify that docs/amtshelfer.md is correctly read without crashing."""
    gemini._get_amtshelfer_rules.cache_clear()
    rules = gemini._get_amtshelfer_rules()
    assert rules is not None
    assert isinstance(rules, str)
    assert len(rules.strip()) > 0


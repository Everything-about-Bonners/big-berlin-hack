import httpx
import pytest

from app.integrations import gemini


def _mock_reply(text):
    class MockResponse:
        def raise_for_status(self): pass
        def json(self):
            return {"candidates": [{"content": {"parts": [{"text": text}]}}]}
    return MockResponse()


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

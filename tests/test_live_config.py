"""Admin live settings (app/live_config.py) and GET /api/config: every flag on/off, limits, models, banners."""

import json

import pytest

from app import guard, live_config, safety
from app.integrations import gemini


@pytest.fixture
def settings(tmp_path, monkeypatch):
    f = tmp_path / "live.json"
    monkeypatch.setenv("APP_SETTINGS_PATH", str(f))

    def write(data):
        f.write_text(json.dumps(data) if not isinstance(data, str) else data)
        live_config.reset_cache()

    return write


def test_defaults_without_file(client):
    c = client.get("/api/config").json()
    assert set(c["flags"]) == set(live_config.FLAGS)
    assert all(v is (k not in live_config.DEFAULT_OFF) for k, v in c["flags"].items())   # call_amt: off
    assert c["languages"] == list(live_config.LANGUAGES)
    assert c["maintenance"] is False and c["announcement"] == ""
    assert c["max_message_chars"] == safety.MAX_MESSAGE_CHARS


def test_invalid_file_means_defaults(settings, client):
    settings("{not json")
    assert all(v is (k not in live_config.DEFAULT_OFF) for k, v in client.get("/api/config").json()["flags"].items())
    settings({"flags": {"voice": "no"}, "limits": {"rate_per_min": -5}, "models": {"answer": "evil-model"}})
    assert live_config.flag("voice") is True
    assert live_config.rate_per_min() == 30
    assert gemini.answer_model() == gemini.MODEL


def test_config_has_no_secrets(settings, client, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "AIza-secret-value")
    settings({"official_domains": ["berlin.de"], "content": {"announcement": "Hi"}})
    body = client.get("/api/config").text
    assert "AIza" not in body and "berlin.de" not in body and '"announcement": "Hi"' in body.replace('":"', '": "')


def test_clarify_flag(settings, client):
    settings({"flags": {"clarify": False}})
    r = client.post("/api/clarify", json={"message": "I want to move to Berlin"})
    assert r.status_code == 200 and r.json() == {"questions": []}
    settings({"flags": {"clarify": True}})
    assert client.post("/api/clarify", json={"message": "I want to move to Berlin"}).status_code == 200


def test_voice_flag(settings, client):
    settings({"flags": {"voice": False}})
    assert client.post("/api/voice/tts", json={"text": "hallo"}).status_code == 503
    assert client.post("/api/voice/stt", content=b"RIFF", headers={"content-type": "audio/wav"}).status_code == 503
    assert client.get("/api/config").json()["flags"]["voice"] is False
    settings({"flags": {"voice": True}})
    assert client.post("/api/voice/tts", json={"text": "hallo"}).status_code != 503 or "turned off" not in \
        client.post("/api/voice/tts", json={"text": "hallo"}).text


def test_form_and_sms_flags(settings, client):
    settings({"flags": {"form_filling": False, "sms_verify": False}})
    r = client.post("/api/cases/nope/form", json={"fields": {}})
    assert r.status_code == 503 and "Form filling" in r.json()["detail"]
    assert client.get("/api/cases/nope/pdf").status_code == 503
    r = client.post("/api/verify/start", json={"case_id": "nope", "phone": "+4915112345678"})
    assert r.status_code == 503 and "SMS" in r.json()["detail"]
    settings({"flags": {"form_filling": True, "sms_verify": True}})
    assert client.post("/api/cases/nope/form", json={"fields": {}}).status_code == 404   # flag on: normal path


def test_language_list(settings, client):
    settings({"languages": ["de", "xx", "en"], "flags": {"language_picker": False}})
    c = client.get("/api/config").json()
    assert c["languages"] == ["en", "de"] and c["flags"]["language_picker"] is False
    settings({"languages": []})
    assert live_config.languages() == ["en"]


def test_maintenance_mode(settings, client):
    settings({"content": {"maintenance": True, "maintenance_message": "Back at 10:00", "announcement": "x"}})
    for path in ("/api/ask", "/api/ask/stream"):
        r = client.post(path, json={"message": "I moved from Bonn to Berlin. How do I register?"})
        assert r.status_code == 503 and r.json()["detail"] == "Back at 10:00"
    assert client.post("/api/clarify", json={"message": "x"}).json() == {"questions": []}
    c = client.get("/api/config").json()
    assert c["maintenance"] is True and c["maintenance_message"] == "Back at 10:00"
    assert client.get("/api/health").status_code == 200
    settings({"content": {"maintenance": False}})
    assert client.post("/api/ask", json={"message": "Tell me a cake recipe"}).status_code == 200


def test_limits(settings, client, monkeypatch):
    settings({"limits": {"rate_per_min": 2, "rate_per_day": 50, "max_message_chars": 100, "ask_budget_s": 30}})
    assert guard._limits() == (2, 50)
    assert live_config.ask_budget_s() == 30.0
    r = client.post("/api/ask", json={"message": "a" * 101})
    assert r.status_code == 413 and "100 characters" in r.json()["detail"]
    monkeypatch.setattr(guard, "client_ip", lambda scope: "203.0.113.9")
    codes = [client.post("/api/ask", json={"message": "Tell me a cake recipe"}).status_code for _ in range(3)]
    assert codes == [200, 200, 429]


def test_models_and_cache_ttl(settings, client):
    from app import agent

    settings({"models": {"answer": "gemini-3.8-flash", "understand": "gemini-3.5-flash"},
              "cache": {"answer_ttl_s": 120}})
    assert gemini.answer_model() == "gemini-3.8-flash" and gemini.understand_model() == "gemini-3.5-flash"
    assert client.get("/api/health").json()["gemini_model"] == "gemini-3.8-flash"
    assert agent.answer_ttl() == 120.0
    settings({})
    assert agent.answer_ttl() == agent.CACHE_TTL_S


def test_domains_still_read_from_the_same_file(settings):
    from app import domains

    settings({"official_domains": ["example.gov.de"], "web_fallback": False, "min_official": 1,
              "flags": {"voice": False}})
    assert domains.is_official("https://example.gov.de/a") and domains.settings()["min_official"] == 1
    settings({"official_domains": "oops", "min_official": "3"})
    assert domains.settings() == {"official_domains": None, "web_fallback": True, "min_official": 3}


def test_admin_cache_clear_drops_in_memory_answers(monkeypatch):
    """The admin dashboard bumps n:answer_gen: workers then forget their in-memory answers too."""
    from app import agent, store

    monkeypatch.setattr(agent, "GEN_CHECK_S", 0.0)
    agent._gen.update(value=None, checked=0.0)
    entry = agent._CacheEntry(situation=agent.Situation(service="anmeldung"), summary="s", items=[], form_id="",
                              created_at=agent.time.monotonic())
    agent._cache["k"] = entry
    assert agent._cache_get("k", 60) is entry
    store.incr("answer_gen", 3600)
    assert agent._cache_get("k", 60) is None and "k" not in agent._cache


def test_direct_actions_flag(settings, client):
    assert client.get("/api/config").json()["flags"]["direct_actions"] is True        # default on
    settings({"flags": {"direct_actions": False}})
    assert client.get("/api/config").json()["flags"]["direct_actions"] is False
    r = client.get("/api/actions", params={"city": "Berlin", "service": "anmeldung"})
    assert r.status_code == 200 and r.json()["actions"] == [] and r.json()["mode"] == "off"

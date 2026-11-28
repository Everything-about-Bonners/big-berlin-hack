import io
import wave

import pytest
from fastapi.testclient import TestClient

from app.integrations import gradium


def generate_dummy_wav() -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\x00" * 32000)
    return buf.getvalue()


def test_voice_stt_unavailable(client: TestClient, monkeypatch):
    def mock_stt_fail(audio, *a, **k):
        raise RuntimeError("Gradium STT failed")

    monkeypatch.setattr(gradium, "stt", mock_stt_fail)

    resp = client.post("/api/voice/stt", content=generate_dummy_wav())
    assert resp.status_code == 503
    assert "Gradium STT is not available" in resp.json()["detail"] and "failed" not in resp.json()["detail"]


def test_voice_tts_unavailable(client: TestClient, monkeypatch):
    def mock_tts_fail(text, *a, **k):
        raise RuntimeError("Gradium TTS failed")

    monkeypatch.setattr(gradium, "tts", mock_tts_fail)

    resp = client.post("/api/voice/tts", json={"text": "hello"})
    assert resp.status_code == 503
    assert "Gradium TTS is not available" in resp.json()["detail"] and "failed" not in resp.json()["detail"]


def test_voice_stt_mock(client: TestClient, monkeypatch):
    if gradium.mode() == "live":
        pytest.skip("Running mock test only when Gradium is not live")

    monkeypatch.setattr(gradium, "stt", lambda audio, *a, **k: "mocked transcription")

    resp = client.post("/api/voice/stt", content=generate_dummy_wav())
    assert resp.status_code == 200
    assert resp.json() == {"text": "mocked transcription"}


def test_voice_tts_mock(client: TestClient, monkeypatch):
    if gradium.mode() == "live":
        pytest.skip("Running mock test only when Gradium is not live")

    monkeypatch.setattr(gradium, "tts", lambda text, *a, **k: generate_dummy_wav())

    resp = client.post("/api/voice/tts", json={"text": "hello"})
    assert resp.status_code == 200
    assert resp.content.startswith(b"RIFF")
    assert resp.headers["content-type"] == "audio/wav"


def test_voice_stt_live(client: TestClient):
    if gradium.mode() != "live":
        pytest.skip(f"Gradium is not live: {gradium.mode()}")

    resp = client.post("/api/voice/stt", content=generate_dummy_wav())
    assert resp.status_code in (200, 400, 422)
    if resp.status_code == 200:
        assert "text" in resp.json()


def test_voice_tts_live(client: TestClient):
    if gradium.mode() != "live":
        pytest.skip(f"Gradium is not live: {gradium.mode()}")

    resp = client.post("/api/voice/tts", json={"text": "hello world"})
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "audio/wav"
    assert resp.content.startswith(b"RIFF")

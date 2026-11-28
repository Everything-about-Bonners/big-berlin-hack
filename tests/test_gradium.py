import json
import struct

import httpx
import pytest

from app.integrations import gradium


@pytest.fixture
def live(monkeypatch):
    monkeypatch.setenv("GRADIUM_API_KEY", "test-key")
    monkeypatch.setattr(gradium, "_client", None)


def _client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_tts_picks_german_voice_and_fixes_wav_sizes(live, monkeypatch):
    seen = {}
    fmt = struct.pack("<IHHIIHH", 16, 1, 1, 48000, 96000, 2, 16)
    wav = b"RIFF\xff\xff\xff\xffWAVEfmt " + fmt + b"data\xff\xff\xff\xff" + b"\x00\x01" * 10

    def handler(request):
        seen.update(json.loads(request.content), key=request.headers["x-api-key"])
        return httpx.Response(200, content=wav, headers={"content-type": "audio/wav"})

    monkeypatch.setattr(gradium, "_client", _client(handler))
    out = gradium.tts("Sie müssen sich innerhalb von 14 Tagen anmelden.")
    assert seen["voice_id"] == gradium.VOICES["de"] and seen["only_audio"] is True and seen["key"] == "test-key"
    assert struct.unpack_from("<I", out, 4)[0] == len(out) - 8
    assert struct.unpack_from("<I", out, 40)[0] == len(out) - 44


def test_stt_joins_text_events(live, monkeypatch):
    lines = [{"type": "ready"}, {"type": "text", "text": "Ich"}, {"type": "step"}, {"type": "text", "text": "bin"},
             {"type": "end_text"}, {"type": "text", "text": "umgezogen."}]
    monkeypatch.setattr(gradium, "_client", _client(
        lambda r: httpx.Response(200, text="\n".join(json.dumps(x) for x in lines))))
    assert gradium.stt(b"RIFF....", "audio/wav") == "Ich bin umgezogen."


def test_stt_rejects_webm(live):
    with pytest.raises(ValueError):
        gradium.stt(b"x", "audio/webm")


def test_unavailable_without_key(monkeypatch):
    monkeypatch.delenv("GRADIUM_API_KEY", raising=False)
    from app.config import MissingKey

    with pytest.raises((gradium.GradiumUnavailable, MissingKey)):
        gradium.tts("hello")

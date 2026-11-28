"""Gradium: realtime voice (STT and TTS). Stretch goal.
Owner: lane:experience (backend file: ping lane:core). Live implementation: Gradium APIs.
Until IMPLEMENTED is True both calls raise GradiumUnavailable, so the API answers 503 and the
UI says so instead of pretending: no canned transcript, no silent audio.
"""

import httpx

from app.config import TIMEOUT_S, IntegrationError, key_mode, require

IMPLEMENTED = True


class GradiumUnavailable(RuntimeError):
    """Raised when Gradium voice is not live (stub mode or missing GRADIUM_API_KEY)."""


def mode() -> str:
    return key_mode(IMPLEMENTED, "GRADIUM_API_KEY")


def stt(audio_bytes: bytes) -> str:
    """Speech to text."""
    if mode() != "live":
        raise GradiumUnavailable(f"Gradium STT is {mode()}")

    api_key = require("GRADIUM_API_KEY", "gradium")

    try:
        response = httpx.post(
            "https://api.gradium.ai/v1/stt",
            headers={"Authorization": f"Bearer {api_key}"},
            files={"file": ("audio.wav", audio_bytes, "audio/wav")},
            timeout=TIMEOUT_S
        )
        response.raise_for_status()
    except httpx.RequestError as e:
        raise IntegrationError(f"Gradium STT request failed: {e}") from e
    except httpx.HTTPStatusError as e:
        raise IntegrationError(f"Gradium STT returned {e.response.status_code}: {e.response.text}") from e

    return response.json()["text"]


def tts(text: str) -> bytes:
    """Text to speech. Returns audio/wav bytes."""
    if mode() != "live":
        raise GradiumUnavailable(f"Gradium TTS is {mode()}")

    api_key = require("GRADIUM_API_KEY", "gradium")

    try:
        response = httpx.post(
            "https://api.gradium.ai/v1/tts",
            headers={"Authorization": f"Bearer {api_key}"},
            json={"text": text, "voice_id": "harper", "output_format": "wav"},
            timeout=TIMEOUT_S
        )
        response.raise_for_status()
    except httpx.RequestError as e:
        raise IntegrationError(f"Gradium TTS request failed: {e}") from e
    except httpx.HTTPStatusError as e:
        raise IntegrationError(f"Gradium TTS returned {e.response.status_code}: {e.response.text}") from e

    return response.content

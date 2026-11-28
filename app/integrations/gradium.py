"""Gradium: realtime voice (STT and TTS). Stretch goal.
Owner: lane:experience (backend file: ping lane:core). Live implementation: Gradium APIs.
Until IMPLEMENTED is True both calls raise GradiumUnavailable, so the API answers 503 and the
UI says so instead of pretending: no canned transcript, no silent audio.
"""

from app.config import key_mode

IMPLEMENTED = False


class GradiumUnavailable(RuntimeError):
    """Raised when Gradium voice is not live (stub mode or missing GRADIUM_API_KEY)."""


def mode() -> str:
    return key_mode(IMPLEMENTED, "GRADIUM_API_KEY")


def stt(audio_bytes: bytes) -> str:
    """Speech to text."""
    if mode() != "live":
        raise GradiumUnavailable(f"Gradium STT is {mode()}")
    raise NotImplementedError  # TODO(experience): Gradium STT call with timeout


def tts(text: str) -> bytes:
    """Text to speech. Returns audio/wav bytes."""
    if mode() != "live":
        raise GradiumUnavailable(f"Gradium TTS is {mode()}")
    raise NotImplementedError  # TODO(experience): Gradium TTS call with timeout

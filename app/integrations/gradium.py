"""Gradium: realtime voice (STT and TTS).
Owner: lane:experience. Live implementation: Gradium APIs.
"""
from app.config import key_mode, require

IMPLEMENTED = False

def mode() -> str:
    return key_mode(IMPLEMENTED, "GRADIUM_API_KEY")

def stt(audio_bytes: bytes) -> str:
    """Speech to text."""
    if IMPLEMENTED:
        raise NotImplementedError
    return "I moved from Bonn to Berlin. How do I register?"

def tts(text: str) -> bytes:
    """Text to speech."""
    if IMPLEMENTED:
        raise NotImplementedError
    return b""

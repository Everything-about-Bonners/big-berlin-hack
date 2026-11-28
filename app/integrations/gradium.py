"""Gradium: realtime voice (STT and TTS) over the REST API (https://docs.gradium.ai).
Owner: lane:experience (backend file: ping lane:core).

- tts(text, language) -> WAV bytes (48 kHz 16-bit mono), voice picked per language.
- stt(audio, content_type) -> transcript; accepts WAV/PCM/Ogg-Opus (the browser records WAV).
Without GRADIUM_API_KEY both raise GradiumUnavailable, so the API answers 503 and the UI says so
instead of pretending: no canned transcript, no silent audio.
"""

import json
import logging
import re
import struct

import httpx

from app.config import key_mode, require

log = logging.getLogger(__name__)

IMPLEMENTED = True
BASE = "https://api.gradium.ai/api"
TIMEOUT_S = 30.0
MAX_TTS_CHARS = 2000

# Official Gradium voices (docs.gradium.ai voice list), one per supported language.
VOICES = {
    "de": "MxhgvuHuUER7qjmL",   # Jule, de-de
    "en": "Bla6SbVMczYnOhfK",   # Marlowe, en-us
    "fr": "0fvH6XAKvA748v2v",   # Tiphaine, fr-fr
    "es": "EttFEG1C64bU6J3t",   # Lucio, es-es
    "pt": "Qit9Oc9fEO9yXsVw",   # Caio, pt-br
}
STT_TYPES = {"audio/wav", "audio/x-wav", "audio/wave", "audio/pcm", "audio/ogg", "audio/opus"}

_client: httpx.Client | None = None


class GradiumUnavailable(RuntimeError):
    """Raised when Gradium voice is not live (stub mode or missing GRADIUM_API_KEY)."""


def mode() -> str:
    return key_mode(IMPLEMENTED, "GRADIUM_API_KEY")


def _http() -> httpx.Client:
    global _client
    if _client is None:
        _client = httpx.Client(timeout=TIMEOUT_S)
    return _client


def _key(kind: str) -> str:
    if mode() != "live":
        raise GradiumUnavailable(f"Gradium {kind} is {mode()}")
    key = require("GRADIUM_API_KEY", "Gradium", IMPLEMENTED)
    if not key:
        raise GradiumUnavailable(f"Gradium {kind} is {mode()}")
    return key


def guess_language(text: str) -> str:
    """Cheap language guess for picking a voice (no extra API call)."""
    t = f" {text.lower()} "
    if re.search(r"[äöüß]| und | die | der | das | sie | nicht | ist | mit ", t):
        return "de"
    if re.search(r" le | la | les | vous | est | pour | avec ", t):
        return "fr"
    if re.search(r" el | los | las | usted | para | con | está ", t):
        return "es"
    if re.search(r" você | não | para o | com | está ", t):
        return "pt"
    return "en"


def fix_wav_header(wav: bytes) -> bytes:
    """Gradium streams WAV with unknown (0xFFFFFFFF) sizes; some players (Safari) need real sizes."""
    if len(wav) < 44 or wav[:4] != b"RIFF" or wav[8:12] != b"WAVE":
        return wav
    out = bytearray(wav)
    struct.pack_into("<I", out, 4, len(out) - 8)
    i = 12
    while i + 8 <= len(out):
        cid, size = out[i:i + 4], struct.unpack_from("<I", out, i + 4)[0]
        if cid == b"data":
            struct.pack_into("<I", out, i + 4, len(out) - i - 8)
            break
        i += 8 + size + (size & 1)
    return bytes(out)


def tts(text: str, language: str | None = None) -> bytes:
    """Text to speech. Returns audio/wav bytes."""
    key = _key("TTS")
    text = (text or "").strip()[:MAX_TTS_CHARS]
    if not text:
        raise ValueError("empty text")
    lang = (language or guess_language(text))[:2].lower()
    body = {"text": text, "voice_id": VOICES.get(lang, VOICES["en"]), "output_format": "wav", "only_audio": True}
    try:
        r = _http().post(f"{BASE}/speech/tts", json=body, headers={"x-api-key": key})
    except httpx.HTTPError as e:
        raise GradiumUnavailable(f"Gradium TTS request failed: {type(e).__name__}") from e
    if r.status_code != 200 or not r.content:
        log.warning("Gradium TTS error %s: %s", r.status_code, r.text[:200])   # upstream text stays in the log
        raise GradiumUnavailable(f"Gradium TTS error {r.status_code}")
    return fix_wav_header(r.content)


def stt(audio_bytes: bytes, content_type: str = "audio/wav", language: str = "any") -> str:
    """Speech to text. language 'any' lets Gradium detect it."""
    key = _key("STT")
    if not audio_bytes:
        raise ValueError("empty audio")
    ctype = (content_type or "audio/wav").split(";")[0].strip().lower()
    if ctype not in STT_TYPES:
        raise ValueError(f"unsupported audio format {ctype}; send WAV, PCM or Ogg/Opus")
    params = {"json_config": json.dumps({"language": language})}
    try:
        r = _http().post(f"{BASE}/speech/asr", params=params, content=audio_bytes,
                         headers={"x-api-key": key, "Content-Type": "audio/wav" if "wav" in ctype else ctype})
    except httpx.HTTPError as e:
        raise GradiumUnavailable(f"Gradium STT request failed: {type(e).__name__}") from e
    if r.status_code != 200:
        log.warning("Gradium STT error %s: %s", r.status_code, r.text[:200])
        raise GradiumUnavailable(f"Gradium STT error {r.status_code}")
    words = []
    for line in r.text.splitlines():
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if msg.get("type") == "text" and msg.get("text"):
            words.append(msg["text"].strip())
        elif msg.get("type") == "error":
            log.warning("Gradium STT error: %s", str(msg.get("message", ""))[:200])
            raise GradiumUnavailable("Gradium STT error")
    return " ".join(w for w in words if w)

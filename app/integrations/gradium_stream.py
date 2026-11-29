"""Gradium streaming STT and TTS over WebSocket for the phone bridge (app/calls.py). Owner: lane:core.

Docs: https://docs.gradium.ai/api-reference/endpoint/stt-websocket and .../tts-websocket. Both take the key in the
x-api-key header and exchange JSON messages with base64 audio. We use pcm_16000 both ways (the phone line's format),
German (STT json_config language "de", TTS voice Jule). Measured on the VM: TTS first audio ~0.2 s; STT words arrive
~1 s after they are spoken, and a "step" message every 80 ms carries the VAD inactivity probability we use as
end-of-turn signal."""

import asyncio
import base64
import json
import logging
from collections.abc import AsyncIterator

from app.config import env

log = logging.getLogger(__name__)
STT_URL = "wss://api.gradium.ai/api/speech/asr"
TTS_URL = "wss://api.gradium.ai/api/speech/tts"
VOICE_DE = "MxhgvuHuUER7qjmL"        # Jule (de-de), same as app/integrations/gradium.py
CONNECT_TIMEOUT_S = 6.0


class StreamError(RuntimeError):
    pass


def _headers() -> dict:
    key = env("GRADIUM_API_KEY")
    if not key:
        raise StreamError("GRADIUM_API_KEY is not set")
    return {"x-api-key": key}


async def _connect(url: str):
    import websockets
    try:
        return await asyncio.wait_for(websockets.connect(url, additional_headers=_headers(), max_size=2**22,
                                                         open_timeout=CONNECT_TIMEOUT_S), CONNECT_TIMEOUT_S + 1)
    except (OSError, asyncio.TimeoutError, Exception) as e:   # websockets raises its own InvalidStatus etc.
        raise StreamError(f"Gradium connect failed ({type(e).__name__})") from e


class STT:
    """One streaming recognition session for the whole call. send(pcm) any time; events() yields
    ("text", str) and ("vad", inactivity_prob_2s) tuples."""

    def __init__(self, language: str = "de"):
        self.language = language
        self.ws = None
        self._buf = bytearray()

    async def start(self) -> None:
        self.ws = await _connect(STT_URL)
        await self.ws.send(json.dumps({"type": "setup", "model_name": "default", "input_format": "pcm_16000",
                                       "json_config": {"language": self.language}}))
        ready = json.loads(await asyncio.wait_for(self.ws.recv(), CONNECT_TIMEOUT_S))
        if ready.get("type") != "ready":
            raise StreamError(f"Gradium STT not ready: {str(ready.get('message', ready.get('type')))[:120]}")

    async def send(self, pcm: bytes) -> None:
        """Buffer to 80 ms chunks (2560 bytes) as the docs recommend."""
        self._buf += pcm
        while len(self._buf) >= 2560:
            chunk, self._buf = bytes(self._buf[:2560]), self._buf[2560:]
            await self.ws.send(json.dumps({"type": "audio", "audio": base64.b64encode(chunk).decode()}))

    async def flush(self, flush_id: int) -> None:
        """Ask for the text of all audio sent so far (answered by a "flushed" event)."""
        if self._buf:
            chunk, self._buf = bytes(self._buf), bytearray()
            await self.ws.send(json.dumps({"type": "audio", "audio": base64.b64encode(chunk).decode()}))
        await self.ws.send(json.dumps({"type": "flush", "flush_id": flush_id}))

    async def events(self) -> AsyncIterator[tuple[str, object]]:
        async for raw in self.ws:
            try:
                msg = json.loads(raw)
            except ValueError:
                continue
            t = msg.get("type")
            if t == "text" and msg.get("text"):
                yield "text", str(msg["text"])
            elif t in ("step", "vad"):
                vad = msg.get("vad") or []
                if len(vad) > 2:
                    yield "vad", float(vad[2].get("inactivity_prob", 0.0))
            elif t == "flushed":
                yield "flushed", msg.get("flush_id")
            elif t == "error":
                raise StreamError(f"Gradium STT error: {str(msg.get('message', ''))[:120]}")
            elif t == "end_of_stream":
                return

    async def close(self) -> None:
        if self.ws is not None:
            try:
                await self.ws.send(json.dumps({"type": "end_of_stream"}))
            except Exception:
                pass
            try:
                await self.ws.close()
            except Exception:
                pass


async def tts_stream(text: str, voice_id: str = VOICE_DE) -> AsyncIterator[bytes]:
    """German speech for one sentence, yielded as pcm_16000 chunks while it is generated."""
    ws = await _connect(TTS_URL)
    try:
        await ws.send(json.dumps({"type": "setup", "voice_id": voice_id, "model_name": "default",
                                  "output_format": "pcm_16000"}))
        await ws.send(json.dumps({"type": "text", "text": text}))
        await ws.send(json.dumps({"type": "end_of_stream"}))
        async for raw in ws:
            msg = json.loads(raw)
            t = msg.get("type")
            if t == "audio" and msg.get("audio"):
                yield base64.b64decode(msg["audio"])
            elif t == "end_of_stream":
                return
            elif t == "error":
                raise StreamError(f"Gradium TTS error: {str(msg.get('message', ''))[:120]}")
    finally:
        try:
            await ws.close()
        except Exception:
            pass

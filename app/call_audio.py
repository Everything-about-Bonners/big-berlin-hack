"""Audio helpers for the phone bridge (app/calls.py). Pure stdlib: 16-bit signed little-endian mono PCM.

Vonage sends and expects audio/l16 at 16 kHz in ~20 ms packets (640 bytes). Gradium streams pcm_16000 both ways,
so normally nothing is resampled; resample() covers voices/formats that only come at 24/48 kHz."""

import array
import math
import sys

RATE = 16000
FRAME_BYTES = 640               # 20 ms at 16 kHz, 16-bit mono


def _samples(pcm: bytes) -> array.array:
    a = array.array("h")
    a.frombytes(pcm[: len(pcm) - (len(pcm) % 2)])
    if sys.byteorder == "big":
        a.byteswap()
    return a


def _bytes(a: array.array) -> bytes:
    if sys.byteorder == "big":
        a = array.array("h", a)
        a.byteswap()
    return a.tobytes()


def resample(pcm: bytes, src_rate: int, dst_rate: int = RATE) -> bytes:
    """Linear-interpolation resampler (good enough for 8 kHz-band phone speech)."""
    if src_rate == dst_rate or not pcm:
        return pcm[: len(pcm) - (len(pcm) % 2)]
    s = _samples(pcm)
    n_out = max(1, int(len(s) * dst_rate / src_rate))
    step = src_rate / dst_rate
    out = array.array("h", bytes(2 * n_out))
    last = len(s) - 1
    for i in range(n_out):
        pos = i * step
        j = int(pos)
        if j >= last:
            out[i] = s[last]
            continue
        frac = pos - j
        out[i] = int(round(s[j] + (s[j + 1] - s[j]) * frac))
    return _bytes(out)


def frames(pcm: bytes, size: int = FRAME_BYTES) -> list[bytes]:
    """Split PCM into fixed-size packets; the last one is padded with silence."""
    out = [pcm[i:i + size] for i in range(0, len(pcm), size)]
    if out and len(out[-1]) < size:
        out[-1] = out[-1] + bytes(size - len(out[-1]))
    return out


def rms(pcm: bytes) -> float:
    s = _samples(pcm)
    if not s:
        return 0.0
    return math.sqrt(sum(x * x for x in s) / len(s))


def duration_s(pcm: bytes, rate: int = RATE) -> float:
    return len(pcm) / 2 / rate


def tone(freq: float, seconds: float, rate: int = RATE, amp: int = 8000) -> bytes:
    """A sine tone (tests and the loopback check)."""
    n = int(seconds * rate)
    a = array.array("h", (int(amp * math.sin(2 * math.pi * freq * i / rate)) for i in range(n)))
    return _bytes(a)

"""Vonage Voice API: outbound calls for "Call the Amt for me" (app/calls.py). Owner: lane:core.

Auth is a JWT (RS256) signed with the Vonage Application's private key (https://developer.vonage.com/en/concepts/
guides/authentication): claims application_id, iat, jti, exp. Keys (never logged, never committed):
- VONAGE_APPLICATION_ID: the Voice-capable Application (created once, free; see docs/DECISIONS.md)
- VONAGE_PRIVATE_KEY_B64: its private key, PEM, base64-encoded so it fits one env line
- VONAGE_VOICE_FROM: a voice-capable number the account owns and that is linked to the Application (E.164)
Calls only go to numbers on CALL_ALLOWED_NUMBERS: create_call() checks again even though app/calls.py already did.
Never log phone numbers."""

import base64
import json
import logging
import secrets
import time

import httpx

from app import call_policy
from app.config import env

log = logging.getLogger(__name__)
BASE_URL = "https://api.nexmo.com"
TIMEOUT_S = 10.0
_client: httpx.Client | None = None


class VoiceError(RuntimeError):
    """A Voice API call failed or is not configured. The message is safe to show (no number, no key)."""


def missing() -> list[str]:
    """Names of the keys calling still needs (empty = configured)."""
    out = [n for n in ("VONAGE_APPLICATION_ID", "VONAGE_PRIVATE_KEY_B64", "VONAGE_VOICE_FROM") if not env(n)]
    if not call_policy.allowed_numbers():
        out.append("CALL_ALLOWED_NUMBERS")
    return out


def mode() -> str:
    m = missing()
    return "live" if not m else f"off ({', '.join(m)} missing)"


def _b64url(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def private_key_pem() -> bytes:
    raw = env("VONAGE_PRIVATE_KEY_B64")
    if not raw:
        raise VoiceError("VONAGE_PRIVATE_KEY_B64 is not set")
    try:
        pem = base64.b64decode(raw, validate=False)
    except ValueError as e:
        raise VoiceError("VONAGE_PRIVATE_KEY_B64 is not valid base64") from e
    if b"PRIVATE KEY" not in pem:
        raise VoiceError("VONAGE_PRIVATE_KEY_B64 is not a PEM private key")
    return pem


def jwt(application_id: str | None = None, pem: bytes | None = None, ttl_s: int = 300, now: float | None = None) -> str:
    """RS256 JWT for the Voice REST API."""
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding

    app_id = application_id or env("VONAGE_APPLICATION_ID")
    if not app_id:
        raise VoiceError("VONAGE_APPLICATION_ID is not set")
    key = serialization.load_pem_private_key(pem or private_key_pem(), password=None)
    iat = int(now if now is not None else time.time())
    header = {"alg": "RS256", "typ": "JWT"}
    claims = {"application_id": app_id, "iat": iat, "exp": iat + ttl_s, "jti": secrets.token_hex(12)}
    signing_input = f"{_b64url(json.dumps(header, separators=(',', ':')).encode())}." \
                    f"{_b64url(json.dumps(claims, separators=(',', ':')).encode())}"
    sig = key.sign(signing_input.encode(), padding.PKCS1v15(), hashes.SHA256())
    return f"{signing_input}.{_b64url(sig)}"


def _http() -> httpx.Client:
    global _client
    if _client is None:
        _client = httpx.Client(base_url=BASE_URL, timeout=TIMEOUT_S)
    return _client


def ncco(ws_uri: str, call_id: str, max_s: int) -> list[dict]:
    """The call's instructions: connect the answered call to our WebSocket bridge, 16 kHz linear PCM.
    The call id travels as a header (it shows in the websocket:connected message)."""
    return [{
        "action": "connect",
        "limit": max_s,
        "endpoint": [{
            "type": "websocket",
            "uri": ws_uri,
            "content-type": "audio/l16;rate=16000",
            "headers": {"call_id": call_id},
        }],
    }]


def create_call(to: str, ws_uri: str, event_url: str, call_id: str, max_s: int) -> str:
    """Start an outbound call to an allowlisted number. Returns the Vonage call uuid."""
    if not call_policy.is_allowed(to):          # defence in depth: app/calls.py checked already
        raise VoiceError("this number is not on the call allowlist")
    sender = call_policy.normalize(env("VONAGE_VOICE_FROM") or "")
    if not sender:
        raise VoiceError("VONAGE_VOICE_FROM is not set (a voice number the Vonage account owns)")
    body = {
        "to": [{"type": "phone", "number": call_policy.normalize(to).lstrip("+")}],
        "from": {"type": "phone", "number": sender.lstrip("+")},
        "ncco": ncco(ws_uri, call_id, max_s),
        "event_url": [event_url],
        "length_timer": max_s,
        "ringing_timer": 45,
    }
    try:
        r = _http().post("/v1/calls", json=body, headers={"Authorization": f"Bearer {jwt()}"})
    except httpx.HTTPError as e:
        raise VoiceError(f"Vonage Voice did not answer ({type(e).__name__})") from e
    if r.status_code >= 300:
        detail = ""
        try:
            d = r.json()
            detail = " ".join(str(d.get(k, "")) for k in ("title", "detail") if d.get(k))[:200]
        except ValueError:
            pass
        log.warning("Vonage create call failed: HTTP %s %s", r.status_code, detail)
        raise VoiceError(f"Vonage refused the call (HTTP {r.status_code}{': ' + detail if detail else ''})")
    uuid = (r.json() or {}).get("uuid")
    if not uuid:
        raise VoiceError("Vonage answered without a call id")
    return uuid


def hangup(uuid: str) -> bool:
    """Best effort: end the call leg. The bridge also closes its WebSocket (code 1000), which ends the call."""
    if not uuid:
        return False
    try:
        r = _http().put(f"/v1/calls/{uuid}", json={"action": "hangup"}, headers={"Authorization": f"Bearer {jwt()}"})
        return r.status_code < 300
    except (httpx.HTTPError, VoiceError) as e:
        log.info("hangup not sent: %s", type(e).__name__)
        return False

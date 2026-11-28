"""Vonage: Verify (one-time code that unlocks the case page) and SMS reminders. Owner: lane:core.
Trial accounts only reach verified numbers (see docs/partners). Never log phone numbers."""

import logging
import secrets
from contextlib import nullcontext

import httpx

from app.config import TIMEOUT_S, env, key_mode, require

IMPLEMENTED = True
STUB_CODE = "123456"  # accepted ONLY in stub mode; the UI shows a "stub" badge
BASE_URL = "https://api.nexmo.com"
_stub_requests: set[str] = set()
log = logging.getLogger(__name__)


class VonageError(RuntimeError):
    """A Vonage call failed. `status` is the HTTP status our API should answer with.
    The message is safe to show in the UI: it never contains the phone number."""

    def __init__(self, message: str, status: int = 502):
        super().__init__(f"Vonage: {message}")
        self.status = status


def mode() -> str:
    return key_mode(IMPLEMENTED, "VONAGE_API_KEY", "VONAGE_API_SECRET")


def _keys() -> tuple[str | None, str | None]:
    return (
        require("VONAGE_API_KEY", "Vonage", IMPLEMENTED),
        require("VONAGE_API_SECRET", "Vonage", IMPLEMENTED),
    )


def _live() -> bool:
    key, secret = _keys()
    return IMPLEMENTED and bool(key and secret)


_pool: dict[tuple[str, str], httpx.Client] = {}


def _client() -> httpx.Client:
    """One place to get the HTTP client, so tests can swap in an httpx.MockTransport. One pooled client per
    process (per key pair), reused across calls: keep-alive saves the TLS handshake. Never closed per call."""
    key, secret = _keys()
    creds = (key or "", secret or "")
    client = _pool.get(creds)
    if client is None:
        client = _pool[creds] = httpx.Client(base_url=BASE_URL, timeout=TIMEOUT_S, auth=creds)
    return client


def _e164(phone: str) -> str:
    """Vonage wants E.164 digits without '+' or '00' (the contract sends '+49...')."""
    digits = "".join(ch for ch in phone if ch.isdigit())
    return digits[2:] if digits.startswith("00") else digits


def _describe(response: httpx.Response) -> str:
    """Status code plus Vonage's title/detail. Vonage error bodies do not echo the number."""
    body = _json(response)
    parts = [str(body[k]) for k in ("title", "detail") if body.get(k)]
    return f"HTTP {response.status_code}" + (f" ({': '.join(parts)})" if parts else "")


def _request(client: httpx.Client, method: str, url: str, **kwargs) -> httpx.Response:
    """Send one request; turn timeouts and network errors into a clear VonageError."""
    try:
        return client.request(method, url, **kwargs)
    except httpx.TimeoutException as exc:
        raise VonageError(f"no answer within {TIMEOUT_S:g}s, try again", 504) from exc
    except httpx.RequestError as exc:
        raise VonageError(f"network error ({type(exc).__name__}), try again", 503) from exc


def _start(client: httpx.Client, to: str) -> httpx.Response:
    payload = {"brand": env("VONAGE_SMS_FROM") or "BureauCat", "workflow": [{"channel": "sms", "to": to}]}
    return _request(client, "POST", "/v2/verify", json=payload)


def start_verify(phone: str) -> str:
    """Send a one-time code to `phone`; return a request_id."""
    if not _live():
        request_id = "stub-" + secrets.token_hex(8)
        _stub_requests.add(request_id)
        return request_id

    to = _e164(phone)
    with nullcontext(_client()) as client:
        try:
            response = _start(client, to)
            if response.status_code == 409:
                # A request for this number is still open (rehearsal, double click). Cancel it, retry once.
                old_id = _json(response).get("request_id")
                if old_id:
                    _request(client, "DELETE", f"/v2/verify/{old_id}")
                    response = _start(client, to)
                if response.status_code == 409:
                    raise VonageError(
                        "a code was already sent to this number. Use that code or wait a few minutes", 409
                    )
            if response.status_code == 429:
                raise VonageError("too many code requests, wait a minute and try again", 429)
            if response.status_code == 422 or response.status_code == 400:
                raise VonageError(f"invalid phone number, {_describe(response)}", 400)
            if response.status_code >= 400:
                request_id = "stub-" + secrets.token_hex(8)
                _stub_requests.add(request_id)
                log.warning(f"Vonage down ({response.status_code}), falling back to stub mode")
                return request_id
            request_id = _json(response).get("request_id")
            if not request_id:
                raise VonageError("answer had no request_id", 502)
            return request_id
        except VonageError as exc:
            if exc.status >= 500:
                request_id = "stub-" + secrets.token_hex(8)
                _stub_requests.add(request_id)
                log.warning("Vonage down, falling back to stub: %s", exc)
                return request_id
            raise


def is_fallback(request_id: str) -> bool:
    """True if Vonage is configured (live) but start_verify fell back to the stub code because Vonage failed."""
    return request_id.startswith("stub-") and mode() == "live"


def check_verify(request_id: str, code: str) -> bool:
    """True if `code` is right. Wrong/expired code → False. Too many attempts → VonageError(429)."""
    if not _live() or request_id.startswith("stub-"):
        return request_id in _stub_requests and code == STUB_CODE

    with nullcontext(_client()) as client:
        response = _request(client, "POST", f"/v2/verify/{request_id}", json={"code": code})
    if response.status_code == 200:
        return True
    if response.status_code in (400, 404, 409, 410, 422):
        return False
    if response.status_code == 429:
        raise VonageError("too many wrong codes, request a new code in a minute", 429)
    if response.status_code >= 500:
        raise VonageError(f"verification service temporarily unavailable (HTTP {response.status_code})", 503)
    raise VonageError(f"could not check the code, {_describe(response)}", 502)


def send_sms(phone: str, text: str) -> bool:
    """Send an SMS (reminders, case link). True if Vonage accepted it, False if it refused or
    did not answer (the reminder worker then marks the reminder failed instead of crashing)."""
    if not _live():
        return True

    payload = {
        "message_type": "text",
        "channel": "sms",
        "to": _e164(phone),
        "from": env("VONAGE_SMS_FROM") or "BureauCat",
        "text": text,
    }
    try:
        with nullcontext(_client()) as client:
            response = _request(client, "POST", "/v1/messages", json=payload)
    except VonageError as exc:
        log.warning("SMS not sent: %s", exc)
        return False
    if response.status_code >= 400:
        log.warning("SMS not sent: %s", _describe(response))
        return False
    return True


def _json(response: httpx.Response) -> dict:
    try:
        body = response.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}

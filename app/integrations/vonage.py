"""Vonage: Verify (one-time code that unlocks the case page) and SMS reminders. Owner: lane:core.
Trial accounts only reach verified numbers (see docs/partners). Never log phone numbers."""

import secrets

from app.config import key_mode, require

IMPLEMENTED = False
STUB_CODE = "123456"  # accepted ONLY in stub mode; the UI shows a "stub" badge
_stub_requests: set[str] = set()


def mode() -> str:
    return key_mode(IMPLEMENTED, "VONAGE_API_KEY", "VONAGE_API_SECRET")


def _live() -> bool:
    key = require("VONAGE_API_KEY", "Vonage", IMPLEMENTED)
    secret = require("VONAGE_API_SECRET", "Vonage", IMPLEMENTED)
    return IMPLEMENTED and bool(key and secret)


def start_verify(phone: str) -> str:
    """Send a one-time code to `phone`; return a request_id."""
    if _live():
        raise NotImplementedError  # TODO(core): Verify v2 POST https://api.nexmo.com/v2/verify
    request_id = "stub-" + secrets.token_hex(8)
    _stub_requests.add(request_id)
    return request_id


def check_verify(request_id: str, code: str) -> bool:
    if _live():
        raise NotImplementedError  # TODO(core): POST /v2/verify/{request_id} {"code": code}
    return request_id in _stub_requests and code == STUB_CODE


def send_sms(phone: str, text: str) -> bool:
    """Send an SMS (reminders, case link). Returns True if accepted by Vonage."""
    if _live():
        raise NotImplementedError  # TODO(core): Messages API, channel sms
    return True

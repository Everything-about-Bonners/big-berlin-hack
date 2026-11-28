"""Vonage: Verify (one-time code that unlocks the case page) and SMS reminders. Owner: lane:core.
Trial accounts only reach verified numbers (see docs/partners). Never log phone numbers."""

import secrets

import httpx

from app.config import TIMEOUT_S, env, key_mode, require

IMPLEMENTED = True
STUB_CODE = "123456"  # accepted ONLY in stub mode; the UI shows a "stub" badge
_stub_requests: set[str] = set()


def mode() -> str:
    return key_mode(IMPLEMENTED, "VONAGE_API_KEY", "VONAGE_API_SECRET")


def _live() -> bool:
    key = require("VONAGE_API_KEY", "Vonage", IMPLEMENTED)
    secret = require("VONAGE_API_SECRET", "Vonage", IMPLEMENTED)
    return IMPLEMENTED and bool(key and secret)


def _auth() -> tuple[str, str]:
    return (
        require("VONAGE_API_KEY", "Vonage", IMPLEMENTED) or "",
        require("VONAGE_API_SECRET", "Vonage", IMPLEMENTED) or "",
    )


def start_verify(phone: str) -> str:
    """Send a one-time code to `phone`; return a request_id."""
    if _live():
        brand = env("VONAGE_SMS_FROM") or "Amtshelfer"
        url = "https://api.nexmo.com/v2/verify"
        payload = {
            "brand": brand,
            "workflow": [{"channel": "sms", "to": phone}]
        }
        with httpx.Client(timeout=TIMEOUT_S) as client:
            response = client.post(url, json=payload, auth=_auth())
            response.raise_for_status()
            return response.json()["request_id"]

    request_id = "stub-" + secrets.token_hex(8)
    _stub_requests.add(request_id)
    return request_id


def check_verify(request_id: str, code: str) -> bool:
    if _live():
        url = f"https://api.nexmo.com/v2/verify/{request_id}"
        payload = {"code": code}
        with httpx.Client(timeout=TIMEOUT_S) as client:
            response = client.post(url, json=payload, auth=_auth())
            if response.status_code == 200:
                return True
            if response.status_code in (400, 404, 409, 410, 422):
                return False
            response.raise_for_status()
            return False

    return request_id in _stub_requests and code == STUB_CODE


def send_sms(phone: str, text: str) -> bool:
    """Send an SMS (reminders, case link). Returns True if accepted by Vonage."""
    if _live():
        url = "https://api.nexmo.com/v1/messages"
        sender = env("VONAGE_SMS_FROM") or "Amtshelfer"
        payload = {
            "message_type": "text",
            "text": text,
            "to": phone,
            "from": sender,
            "channel": "sms"
        }
        with httpx.Client(timeout=TIMEOUT_S) as client:
            response = client.post(url, json=payload, auth=_auth())
            response.raise_for_status()
            return True

    return True

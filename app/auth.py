"""Case tokens: issued after a successful Vonage Verify, required for the case page and secure fields."""

import hashlib
import hmac
import secrets

from app.config import env

# APP_SECRET should be set on the VM; a random fallback means tokens die on restart (fine for dev).
_SECRET = (env("APP_SECRET") or secrets.token_hex(32)).encode()


def issue(case_id: str) -> str:
    sig = hmac.new(_SECRET, case_id.encode(), hashlib.sha256).hexdigest()[:32]
    return f"{case_id}.{sig}"


def valid(case_id: str, token: str | None) -> bool:
    return bool(token) and hmac.compare_digest(issue(case_id), token)

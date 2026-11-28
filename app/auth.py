"""Case tokens: issued after a successful Vonage Verify, required for the case page and secure fields."""

import hashlib
import hmac
import os
import secrets
import time
from datetime import datetime

from app.config import env

# APP_SECRET should be set on the VM; a random fallback means tokens die on restart (fine for dev).
_SECRET = (env("APP_SECRET") or secrets.token_hex(32)).encode()
TOKEN_TTL_S = int(os.environ.get("CASE_TOKEN_TTL_S", str(7 * 86400)))
# Tokens issued before expiry existed ("<case>.<sig>") keep working until this date, so a tab verified before the
# deploy (e.g. a prepared demo case) is not locked out the night before the demo. After it they are rejected.
LEGACY_UNTIL = datetime.fromisoformat(os.environ.get("CASE_TOKEN_LEGACY_UNTIL", "2026-12-06T00:00:00+00:00"))


def _sig(msg: str) -> str:
    return hmac.new(_SECRET, msg.encode(), hashlib.sha256).hexdigest()[:32]


def issue(case_id: str, now: float | None = None) -> str:
    """Case token "<case_id>.<expires unix>.<hmac>", valid for TOKEN_TTL_S."""
    exp = int((now or time.time()) + TOKEN_TTL_S)
    return f"{case_id}.{exp}.{_sig(f'{case_id}.{exp}')}"


def valid(case_id: str, token: str | None, now: float | None = None) -> bool:
    if not token:
        return False
    now = now or time.time()
    head, _, sig = token.rpartition(".")
    tok_case, _, exp = head.rpartition(".")
    if tok_case and exp.isdigit():
        return (hmac.compare_digest(tok_case, case_id) and int(exp) > now
                and hmac.compare_digest(_sig(f"{case_id}.{exp}"), sig))
    # legacy token without expiry
    return (now < LEGACY_UNTIL.timestamp() and hmac.compare_digest(head, case_id)
            and hmac.compare_digest(_sig(case_id), sig))


def hash_password(password: str, salt: bytes | None = None) -> str:
    """Hash a password using PBKDF2-HMAC-SHA256 with a cryptographically secure random per-password salt."""
    if salt is None:
        salt = secrets.token_bytes(16)
    key = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 100_000)
    return f"{salt.hex()}${key.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a password against a stored salt$key hash using constant-time comparison."""
    try:
        salt_hex, key_hex = stored_hash.split("$", 1)
        salt = bytes.fromhex(salt_hex)
        expected_key = bytes.fromhex(key_hex)
        key = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 100_000)
        return hmac.compare_digest(key, expected_key)
    except Exception:
        return False


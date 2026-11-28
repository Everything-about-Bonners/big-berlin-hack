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


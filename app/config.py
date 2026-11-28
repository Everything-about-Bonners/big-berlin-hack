"""Environment config. Keys are read only from env vars (names listed in .env.example)."""

import os

TIMEOUT_S = float(os.environ.get("HTTP_TIMEOUT_S", "15"))


def env(name: str) -> str | None:
    value = os.environ.get(name, "").strip()
    return value or None


def allow_stubs() -> bool:
    """AMTSHELFER_ALLOW_STUBS=1 (default): a missing key switches that integration to a clearly
    labelled stub. Set to 0 on stage so a missing key fails loudly instead of faking data."""
    return os.environ.get("AMTSHELFER_ALLOW_STUBS", "1") != "0"


def readiness() -> dict[str, str | bool]:
    """Report the readiness of the application configuration."""
    return {
        "app_secret": "set" if env("APP_SECRET") else "random (APP_SECRET missing)",
        "public_base_url": "set" if env("PUBLIC_BASE_URL") else "missing",
        "allow_stubs": allow_stubs(),
    }


class MissingKey(RuntimeError):
    def __init__(self, var: str, partner: str):
        super().__init__(f"{partner}: environment variable {var} is not set")
        self.var = var


class IntegrationError(RuntimeError):
    """A partner API call failed (HTTP error, timeout, bad response). Mapped to HTTP 502."""


def require(var: str, partner: str, implemented: bool = True) -> str | None:
    """Return the key, None if stubs are allowed, or raise MissingKey naming the variable.
    Not-yet-implemented integrations never raise: they are always the labelled stub."""
    value = env(var)
    if value is None and implemented and not allow_stubs():
        raise MissingKey(var, partner)
    return value


def key_mode(implemented: bool, *names: str) -> str:
    """'live' only when the integration is implemented AND all its keys are set."""
    if not implemented:
        return "stub (not implemented yet)"
    missing = [n for n in names if env(n) is None]
    return "live" if not missing else f"stub ({', '.join(missing)} missing)"

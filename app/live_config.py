"""Live app settings, edited by the team in the admin dashboard (/team/admin) without a redeploy.

Owner: lane:head
The file (settings.json on the VM, mounted read-only into the container at APP_SETTINGS_PATH) is re-read at most
every CACHE_S seconds. Missing file, invalid JSON or an out-of-range value = the built-in default for that value,
so a broken file can never take the app down. Env vars stay the defaults (RATE_LIMIT_PER_MIN, ASK_MAX_CHARS, …):
a value in the file overrides them, an absent value keeps them. See docs/DECISIONS.md "Live config file".
"""

import json
import os
import threading
import time
from pathlib import Path

CACHE_S = 10.0
LANGUAGES = ("en", "de", "uk", "ar", "ru", "tr", "es", "fr")
# Models the admin dropdown offers (and the only ones accepted from the file).
KNOWN_MODELS = ("gemini-3.5-flash", "gemini-3.8-flash", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite",
                "gemini-2.5-flash")
FLAGS = ("clarify", "voice", "language_picker", "form_filling", "sms_verify", "direct_actions")
DEFAULT_MAINTENANCE_MESSAGE = "BureauCat is down for a short maintenance. Please try again in a few minutes."

_cache: dict = {"t": 0.0, "data": {}}
_mu = threading.Lock()


def path() -> Path:
    return Path(os.environ.get("APP_SETTINGS_PATH", "/srv/app/config/settings.json"))


def raw() -> dict:
    """The parsed file ({} if missing or invalid), cached for CACHE_S seconds."""
    now = time.time()
    if now - _cache["t"] <= CACHE_S:
        return _cache["data"]
    with _mu:
        if now - _cache["t"] <= CACHE_S:
            return _cache["data"]
        data: dict = {}
        try:
            p = path()
            if p.is_file():
                loaded = json.loads(p.read_text(encoding="utf-8"))
                data = loaded if isinstance(loaded, dict) else {}
        except Exception:  # noqa: BLE001 - a broken file must never break the app
            data = {}
        _cache.update(t=now, data=data)
    return data


def reset_cache() -> None:
    _cache.update(t=0.0, data={})


def _section(name: str) -> dict:
    v = raw().get(name)
    return v if isinstance(v, dict) else {}


def flag(name: str) -> bool:
    """Feature flag: every flag defaults to on."""
    v = _section("flags").get(name, True)
    return v if isinstance(v, bool) else True


def _int(section: str, key: str, env: str, default: int, lo: int, hi: int) -> int:
    v = _section(section).get(key)
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi:
        try:
            return int(float(os.environ.get(env, str(default))))
        except ValueError:
            return default
    return int(v)


def rate_per_min() -> int:
    return _int("limits", "rate_per_min", "RATE_LIMIT_PER_MIN", 30, 1, 10000)


def rate_per_day() -> int:
    return _int("limits", "rate_per_day", "RATE_LIMIT_PER_DAY", 300, 1, 1000000)


def max_message_chars() -> int:
    return _int("limits", "max_message_chars", "ASK_MAX_CHARS", 1000, 50, 2000)   # request model caps at 2000


def ask_budget_s() -> float:
    return float(_int("limits", "ask_budget_s", "ASK_BUDGET_S", 60, 10, 180))


def answer_cache_ttl_s(default: float) -> float:
    v = _section("cache").get("answer_ttl_s")
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= 7 * 86400:
        return default
    return float(v)


def model(kind: str, default: str) -> str:
    """kind = 'answer' or 'understand'. Only known model names are accepted."""
    v = _section("models").get(kind)
    return v if isinstance(v, str) and v in KNOWN_MODELS else default


def languages() -> list[str]:
    v = raw().get("languages")
    if not isinstance(v, list):
        return list(LANGUAGES)
    out = [x for x in LANGUAGES if x in v]
    return out or ["en"]


def maintenance() -> str | None:
    """The maintenance message when maintenance mode is on, else None."""
    c = _section("content")
    if c.get("maintenance") is not True:
        return None
    msg = c.get("maintenance_message")
    return msg.strip()[:500] if isinstance(msg, str) and msg.strip() else DEFAULT_MAINTENANCE_MESSAGE


def announcement() -> str:
    v = _section("content").get("announcement")
    return v.strip()[:500] if isinstance(v, str) else ""


def public() -> dict:
    """What GET /api/config exposes to the UI: flags and banner texts only, nothing secret."""
    m = maintenance()
    return {
        "flags": {f: flag(f) for f in FLAGS},
        "languages": languages(),
        "max_message_chars": max_message_chars(),
        "maintenance": m is not None,
        "maintenance_message": m or "",
        "announcement": announcement(),
    }

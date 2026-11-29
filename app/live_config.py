"""Live app settings, edited by the team in the admin dashboard (/team/admin) without a redeploy.

Owner: lane:head
The file (settings.json on the VM, mounted read-only into the container at APP_SETTINGS_PATH) is re-read at most
every CACHE_S seconds. Missing file, invalid JSON or an out-of-range value = the built-in default for that value,
so a broken file can never take the app down. Env vars stay the defaults (RATE_LIMIT_PER_MIN, ASK_MAX_CHARS, …):
a value in the file overrides them, an absent value keeps them. See docs/DECISIONS.md "Live config file".
"""

import contextvars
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
FLAGS = ("clarify", "voice", "language_picker", "form_filling", "sms_verify", "direct_actions", "snap_letter",
         "tell_it_once", "call_amt")
# Flags that stay OFF unless the file turns them on ("Call the Amt": only after a real end-to-end call worked).
DEFAULT_OFF = ("call_amt",)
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
        except Exception:
            data = {}
        _cache.update(t=now, data=data)
    return data


def reset_cache() -> None:
    _cache.update(t=0.0, data={})


def _section(name: str) -> dict:
    v = raw().get(name)
    return v if isinstance(v, dict) else {}


def flag(name: str) -> bool:
    """Feature flag: every flag defaults to on, except DEFAULT_OFF ones."""
    default = name not in DEFAULT_OFF
    v = _section("flags").get(name, default)
    return v if isinstance(v, bool) else default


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
    """kind = 'answer', 'understand' or 'letter'. Only known model names are accepted."""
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
        "quick_start": quick_starts(),
    }


_ct_cache: dict = {"src": None, "data": None}
# The admin dashboard's "Test" runs understand + clarify with the UNSAVED case types (POST /api/admin/case-types/test).
case_types_override: contextvars.ContextVar = contextvars.ContextVar("case_types_override", default=None)


def case_types() -> list[dict]:
    """All case types (app/case_types.py), enabled or not: the file's "case_types" list checked leniently (unknown
    form ids and domains off the allowlist dropped), else the built-in defaults. Re-parsed only when the file
    content changes (raw() is cached for CACHE_S seconds)."""
    from app import case_types as ct
    if case_types_override.get() is not None:
        return case_types_override.get()
    src = raw().get("case_types")
    if _ct_cache["data"] is not None and _ct_cache["src"] is src:
        return _ct_cache["data"]
    try:
        from app.domains import official_domains
        from app.forms import filler
        data = ct.lenient(src, set(filler.library()), set(official_domains()))
    except Exception:
        data = ct.defaults()
    _ct_cache.update(src=src, data=data)
    return data


def enabled_case_types() -> list[dict]:
    return [t for t in case_types() if t["enabled"]]


def case_type(type_id: str | None) -> dict | None:
    """The ENABLED case type with this id, else None."""
    return next((t for t in enabled_case_types() if t["id"] == type_id), None) if type_id else None


def quick_starts() -> list[dict]:
    """Intro pills for GET /api/config: enabled types with quick start on."""
    out = []
    for t in enabled_case_types():
        q = t["quick_start"]
        if q["enabled"] and q["prompt"].get("en"):
            out.append({"id": t["id"], "label": q["label"] or {"en": t["names"]["en"]}, "prompt": q["prompt"]})
    return out

"""Safety rules for "Call the Amt for me" (app/calls.py). Owner: lane:core. See docs/DECISIONS.md "Call the Amt".

- Calls ONLY go to numbers on CALL_ALLOWED_NUMBERS (env, comma-separated E.164). Empty list = calling disabled.
  The browser never sends a number: it picks an index into this list, shown masked.
- Max MAX_CALL_S per call, MAX_CALLS_PER_HOUR overall, MAX_CALLS_PER_IP_HOUR per IP, one call at a time.
- Sensitive values (tax ID, passport/ID numbers, IBAN, religion) never reach the AI or the phone line:
  safe_facts() keeps only whitelisted, non-sensitive case facts and redacts sensitive patterns from free text."""

import os
import re
import time

from app import store

MAX_CALL_S = 240                 # 4 minutes per call (Vonage length_timer + our own timer)
WRAP_UP_S = 215                  # the agent starts saying goodbye here
MAX_CALLS_PER_HOUR = 5           # all users together
MAX_CALLS_PER_IP_HOUR = 3
ACTIVE_LOCK_S = MAX_CALL_S + 90  # one call at a time; the lock expires even if a worker dies mid-call

_E164 = re.compile(r"^\+[1-9]\d{6,14}$")


def normalize(number: str) -> str:
    """'+49 151 2345-678' / '0049…' -> '+491512345678'; '' if not a plausible E.164 number."""
    s = re.sub(r"[\s().\-/]", "", number or "")
    if s.startswith("00"):
        s = "+" + s[2:]
    return s if _E164.match(s) else ""


def allowed_numbers() -> list[str]:
    raw = os.environ.get("CALL_ALLOWED_NUMBERS", "")
    out: list[str] = []
    for part in raw.split(","):
        n = normalize(part)
        if n and n not in out:
            out.append(n)
    return out


def is_allowed(number: str) -> bool:
    n = normalize(number)
    return bool(n) and n in allowed_numbers()


def mask(number: str) -> str:
    """'+491512345678' -> '+49 ••• ••• 678' (what the browser may see)."""
    n = normalize(number)
    return f"{n[:3]} ••• ••• {n[-3:]}" if n else "•••"


def number_choices() -> list[dict]:
    return [{"index": i, "label": mask(n)} for i, n in enumerate(allowed_numbers())]


def number_at(index: int) -> str | None:
    nums = allowed_numbers()
    return nums[index] if 0 <= index < len(nums) else None


# ---------------------------------------------------------------- limits

def _hour() -> str:
    return time.strftime("%Y%m%d%H", time.gmtime())


def limit_reason(ip: str) -> str | None:
    """Why a new call may not start now (None = allowed). Does not count anything."""
    if store.count(f"calls:hour:{_hour()}") >= MAX_CALLS_PER_HOUR:
        return f"The call limit ({MAX_CALLS_PER_HOUR} calls per hour) is reached. Please try again later."
    if store.count(f"calls:ip:{ip}:{_hour()}") >= MAX_CALLS_PER_IP_HOUR:
        return f"You can start {MAX_CALLS_PER_IP_HOUR} calls per hour. Please try again later."
    if store.get("calls:active"):
        return "Another call is running right now. Please try again in a few minutes."
    return None


def take_slot(ip: str, call_id: str) -> str | None:
    """Count the call and take the one-call-at-a-time lock. Returns an error text, or None when the call may start."""
    reason = limit_reason(ip)
    if reason:
        return reason
    token = store.acquire("calls:active-lock", ACTIVE_LOCK_S)
    if token is None:
        return "Another call is running right now. Please try again in a few minutes."
    store.put("calls:active", {"call_id": call_id, "lock": token}, ACTIVE_LOCK_S)
    store.incr(f"calls:hour:{_hour()}", 3600)
    store.incr(f"calls:ip:{ip}:{_hour()}", 3600)
    return None


def release_slot(call_id: str) -> None:
    cur = store.get("calls:active")
    if isinstance(cur, dict) and cur.get("call_id") == call_id:
        store.release("calls:active-lock", cur.get("lock", ""))
        store.delete("calls:active")


# ---------------------------------------------------------------- sensitive data

# Only these case facts may reach Gemini and the phone line.
SAFE_KEYS = ("name", "goal", "service", "city", "from_city", "move_in_date", "preferred_dates", "needs", "notes",
             "language")
FACT_MAX = {"notes": 600, "needs": 300, "goal": 300, "preferred_dates": 200}
# Keys that are never copied, even if a caller passes them (form fields, secure fields).
SENSITIVE_KEYS = re.compile(r"tax|steuer|idnr|passport|pass_?nr|reisepass|ausweis|id_?card|id_?number|iban|bic|"
                            r"bank|konto|religion|konfession|relig", re.I)
_REDACT = [
    re.compile(r"\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]{4}){3,7}(?:\s?[A-Z0-9]{1,4})?\b"),        # IBAN
    re.compile(r"\b\d(?:[ ]?\d){10}\b"),                                                   # 11-digit tax ID
    re.compile(r"\b(?=[A-Z0-9]*\d)(?=[A-Z0-9]*[A-Z])[CFGHJKLMNPRTVWXYZ0-9]{9,10}\b"),      # passport / ID card no.
    re.compile(r"\b\d{7,}\b"),                                                             # any long number
    re.compile(r"\b(?:r[öo]misch[- ]?katholisch\w*|katholisch\w*|evangelisch\w*|protestant\w*|catholic\w*|"
               r"muslim\w*|muslimisch\w*|islam\w*|j[üu]disch\w*|jewish|juden\w*|orthodox\w*|buddhist\w*|"
               r"hindu\w*|konfession\w*|religion\w*|religious|confession|kirchensteuer\w*|church tax|"
               r"atheist\w*|konfessionslos)\b", re.I),
]
# A labelled value ("Steuer-ID 123…"); the value must contain a digit, so "Personalausweis" alone stays.
_LABELLED = re.compile(r"(?i)\b(?:steuer-?id|tax ?id|idnr|iban|bic|pass(?:port)?(?:nummer| number| no\.?)?|"
                       r"ausweis(?:nummer)?|id card(?: number)?|personalausweis)\s*[:#]?\s*(?=\S*\d)\S+")


def redact(text: str) -> str:
    """Remove sensitive values from free text before it goes to the AI."""
    t = _REDACT[0].sub("[removed]", text or "")       # IBAN first: its digit groups look like other numbers
    t = _LABELLED.sub("[removed]", t)
    for rx in _REDACT[1:]:
        t = rx.sub("[removed]", t)
    return t


def safe_facts(raw: dict) -> dict:
    """Whitelisted, non-sensitive, length-capped case facts. Everything else is dropped."""
    out: dict[str, str] = {}
    for k in SAFE_KEYS:
        v = raw.get(k)
        if v is None or SENSITIVE_KEYS.search(k):
            continue
        s = " ".join(str(v).split())[:FACT_MAX.get(k, 120)]
        s = redact(s).strip()
        if s:
            out[k] = s
    return out

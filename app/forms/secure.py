"""Secure-page values (ID/passport numbers, tax IDs, IBAN, religion): validation and masking.

These values are typed by the user on the SMS-verified secure page only. They are never sent to the AI, never
cached in a PDF, and only merged into the official PDF server-side when the case's token is presented."""

import re

_TAX_ID = re.compile(r"^\d{11}$")
_IBAN = re.compile(r"^[A-Z]{2}\d{2}[A-Z0-9]{11,30}$")


def normalise(key: str, value: str) -> str:
    v = (value or "").strip()
    if key.endswith("tax_id"):
        return re.sub(r"[\s/.-]", "", v)
    if key == "iban":
        return re.sub(r"\s", "", v).upper()
    return v


def _iban_ok(iban: str) -> bool:
    moved = iban[4:] + iban[:4]
    return int("".join(str(int(c, 36)) for c in moved)) % 97 == 1


def validate(key: str, value: str) -> str | None:
    """None if fine, else a short message (never echoing the value)."""
    if not value:
        return None
    if key.endswith("tax_id") and not _TAX_ID.match(value):
        return "a tax ID (Steuer-ID) has exactly 11 digits"
    if key == "iban" and not (_IBAN.match(value) and _iban_ok(value)):
        return "this IBAN is not valid (check for typos)"
    if len(value) > 60:
        return "too long"
    return None


def mask(value: str) -> str:
    """'12345678901' -> '•••• •••• 901': enough to recognise your own number, useless to anyone else."""
    v = re.sub(r"\s", "", value or "")
    if not v:
        return ""
    if len(v) <= 4:
        return "•" * len(v)
    hidden = "•" * (len(v) - 3)
    shown = hidden + v[-3:]
    return " ".join(shown[i:i + 4] for i in range(0, len(shown), 4))

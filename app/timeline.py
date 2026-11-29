"""The person's own time frame ("I arrive in 8 months"): real dates for the steps that depend on the arrival day,
and the SMS reminders that follow them. Owner: lane:experience (case page), called by PATCH /api/cases/{id}/timeline.

Only dates the rules actually give are set, nothing is invented:
- register your address (+ the landlord confirmation it needs): within 14 days after moving in (BMG § 17 (1)),
- steps that must be done before entering Germany (visa, entry): by the arrival day.
Every other step keeps the due date / label the agent gave it.
Pure functions (no I/O) so they are easy to test; the endpoint stores the result."""

import re
from datetime import date, datetime, timedelta, timezone

from app import i18n

REGISTRATION_DAYS = 14          # BMG § 17 (1): register within two weeks after moving in

MAX_AHEAD_DAYS = 3 * 365          # a plan further out than 3 years is a typo
MAX_BEHIND_DAYS = 365             # moved in up to a year ago
REMINDER_HOUR_UTC = 8             # 09:00 Berlin in winter
MAX_REMINDERS = 6

_REGISTER = re.compile(r"\b(anmeld\w*|wohnsitz\w*|register\w*\s+(your\s+)?(new\s+)?(address|residence|flat|home)|"
                       r"registration\s+of\s+(your\s+)?address|address\s+registration|meldebescheinigung)\b", re.I)
_LANDLORD = re.compile(r"\b(landlord|wohnungsgeber\w*|move-in\s+confirmation)\b", re.I)
_BEFORE = re.compile(r"\b(visa\w*|visum\w*|einreise\w*|entry\s+permit|before\s+(you\s+)?(arriv\w*|enter\w*|travel\w*|"
                     r"mov\w*|com\w*)|from\s+abroad|blocked\s+account|sperrkonto)\b", re.I)


_ON_THE_DAY = re.compile(r"^\s*(bring|take|have)\b", re.I)   # "Bring passport/ID, the form and the landlord ..."


def kind(item: dict) -> str | None:
    """"register", "landlord", "before" (by arrival) or None (keeps its own date)."""
    text = f"{item.get('id', '')} {item.get('title', '')}"
    if item.get("id") == "bring" or _ON_THE_DAY.search(item.get("title") or ""):
        return None                      # what to bring on the appointment day: no deadline of its own
    if item.get("id") == "register" or _REGISTER.search(text):
        return "register"
    if item.get("id") == "landlord" or _LANDLORD.search(text):
        return "landlord"
    if _BEFORE.search(text) or _BEFORE.search(item.get("detail") or ""):
        return "before"
    return None


def parse_arrival(value: str | None, today: date) -> date | None:
    """ISO date -> date within the allowed window; None = "already here" (counts from today). ValueError if bad."""
    if value in (None, ""):
        return None
    d = date.fromisoformat(str(value)[:10])
    if not (today - timedelta(days=MAX_BEHIND_DAYS) <= d <= today + timedelta(days=MAX_AHEAD_DAYS)):
        raise ValueError("arrival date out of range")
    return d


def retime(checklist: list[dict], arrival: date | None, today: date, lang: str = "en") -> list[dict]:
    """New checklist dicts with dates from the arrival day. arrival None = already here (today)."""
    base = arrival or today
    out = []
    for item in checklist:
        it = dict(item)
        k = kind(it)
        if k in ("register", "landlord"):
            due = base + timedelta(days=REGISTRATION_DAYS)
            it["due"], it["due_label"] = due.isoformat(), i18n.by_date(due, lang)
        elif k == "before" and arrival and arrival > today:
            it["due"], it["due_label"] = arrival.isoformat(), i18n.by_date(arrival, lang)
        out.append(it)
    return out


def plan_reminders(checklist: list[dict], old: list[dict], now: datetime) -> list[dict]:
    """Scheduled SMS reminders for the dated steps: 3 days before each deadline, and 30 days before a step that is
    due by the arrival day (a visa takes weeks). Sent / failed reminders are kept as history; old scheduled ones are
    replaced. Never in the past, at most MAX_REMINDERS, earliest first."""
    keep = [r for r in old if r.get("status") in ("sent", "failed")]
    planned: list[dict] = []
    for item in checklist:
        if not item.get("due"):
            continue
        try:
            due = date.fromisoformat(str(item["due"])[:10])
        except ValueError:
            continue
        k = kind(item)
        leads = [(3, "3 days left to register" if k == "register" else f"3 days left: {item.get('title', '')}")]
        if k == "before":
            leads.append((30, f"30 days until you arrive: {item.get('title', '')}"))
        for days, text in leads:
            at = datetime(due.year, due.month, due.day, REMINDER_HOUR_UTC, tzinfo=timezone.utc) - timedelta(days=days)
            if at > now:
                planned.append({"send_at": at.isoformat(), "text": text[:160], "status": "scheduled"})
    planned.sort(key=lambda r: (r["send_at"], r["text"] != "3 days left to register"))   # register wins a tie
    seen, uniq = set(), []
    for r in planned:                      # one SMS per moment (register + landlord share a date)
        if r["send_at"] not in seen:
            seen.add(r["send_at"])
            uniq.append(r)
    return keep + uniq[:MAX_REMINDERS]

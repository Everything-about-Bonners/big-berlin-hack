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


_IN_GERMANY = re.compile(r"ausl(ä|ae)nderbeh(ö|oe)rde|immigration office|residence permit|aufenthalts(erlaubnis|titel)",
                         re.I)


def kind(item: dict) -> str | None:
    """"register", "landlord", "before" (by arrival) or None (keeps its own date)."""
    text = f"{item.get('id', '')} {item.get('title', '')}"
    if item.get("id") == "bring" or _ON_THE_DAY.search(item.get("title") or ""):
        return None                      # what to bring on the appointment day: no deadline of its own
    if item.get("id") == "register" or _REGISTER.search(text):
        return "register"
    if item.get("id") == "landlord" or _LANDLORD.search(text):
        return "landlord"
    # the title only: an after-arrival step's detail often mentions the visa it was entered with
    if _BEFORE.search(text) and not _IN_GERMANY.search(item.get("title") or ""):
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


# ---------------------------------------------------------------- newborn: dates from the birthday
_KINDERGELD_APPLY = re.compile(r"kindergeld", re.I)
_ELTERNGELD_APPLY = re.compile(r"elterngeld", re.I)
_APPLY = re.compile(r"apply|application|antrag|beantrag|einreich|submit|заявлен|подач|подать|заяв|подан", re.I)
_BIRTH_REG = re.compile(r"standesamt|birth certificate|geburtsurkunde|geburt\w* anzeig|register the birth|"
                        r"свидетельств\w* о рождении|свідоцтв\w* про народження", re.I)


def _add_months(d: date, n: int) -> date:
    y, m = divmod(d.month - 1 + n, 12)
    y, m = d.year + y, m + 1
    last = (date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)).day
    return date(y, m, min(d.day, last))


def birth_deadlines(birth: date) -> dict[str, date]:
    """Verified on 2026-11-29: birth registration at the Standesamt within one week (familienportal.de);
    Elterngeld is paid back only for the last 3 months of life before the month of life the application arrives in
    (§ 7 (1) BEEG) -> apply before the 4th month of life ends; Kindergeld is paid back up to 6 months
    (familienportal.de) -> apply by the end of the 6th month after the birth month."""
    end_of = lambda d: _add_months(d.replace(day=1), 1) - timedelta(days=1)   # noqa: E731
    return {"birth_registration": birth + timedelta(days=7),
            "elterngeld": _add_months(birth, 4) - timedelta(days=1),
            "kindergeld": end_of(_add_months(birth.replace(day=1), 6))}


def birth_kind(item: dict) -> str | None:
    text = f"{item.get('id', '')} {item.get('title', '')}"
    if _BIRTH_REG.search(text) and not _APPLY.search(item.get("title") or "") or "standesamt" in text.lower():
        return "birth_registration"
    if _ELTERNGELD_APPLY.search(text) and _APPLY.search(text):
        return "elterngeld"
    if _KINDERGELD_APPLY.search(text) and _APPLY.search(text):
        return "kindergeld"
    return None


def retime_birth(checklist: list[dict], birth: date, lang: str = "en") -> list[dict]:
    """New checklist dicts with the dates that follow from the child's birthday; other steps unchanged."""
    dates = birth_deadlines(birth)
    out = []
    for item in checklist:
        it = dict(item)
        k = birth_kind(it)
        if k:
            it["due"], it["due_label"] = dates[k].isoformat(), i18n.by_date(dates[k], lang)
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

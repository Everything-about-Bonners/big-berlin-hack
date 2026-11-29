"""Snap a letter: a photo / PDF of a letter from a German office -> deadline, plain-language explanation and new
steps on the path map. Owner: lane:core (API) + lane:experience (web/letters.js).

POST /api/letters {image (base64), mime, case_id?, language?} (+ Authorization: case token or owner token)
1. Gemini vision (gemini-3.5-flash, strict JSON schema) reads the letter: office, type, subject, facts, deadline
   (an explicit date, or a relative period such as "innerhalb eines Monats nach Bekanntgabe"), action, amount,
   reference number, explanation in the user's language, 2-5 next steps, whether to get advice.
2. Every string Gemini returns is masked here (IBAN, Steuer-ID, passport / ID-card, social insurance numbers);
   the reference number keeps only its last 3 characters. Only these masked fields are stored.
3. A relative period is computed in code (compute_deadline): letter date + 4 days (legal presumption of delivery
   by post, § 41 Abs. 2 VwVfG / § 37 Abs. 2 SGB X / § 122 Abs. 2 AO since 1 Jan 2025) + the period (§ 188 BGB),
   moved to the next working day if it ends on a weekend or national holiday (§ 31 Abs. 3 VwVfG / § 26 Abs. 3
   SGB X / § 108 Abs. 3 AO). The legal basis and the office's page are linked via Tavily on official domains.
4. Inside a case the letter becomes a new branch of the map (a letter node + its next steps, appended to the
   checklist); without a case a new case of service "letter" is created (it joins "My cases" like any other).
5. A verified phone gets reminders at deadline -3 and -1 days (the existing reminder worker) and one immediate
   confirmation SMS; an unverified number never gets an SMS.

PRIVACY (docs/DECISIONS.md "Snap a letter"): the browser blacks out ID / tax / bank numbers BEFORE upload (the
redacted pixels never leave the device). The image is processed in memory only: it is never written to ClickHouse,
the store, a log or the disk, and the reference is dropped right after the Gemini call."""

import base64
import binascii
import logging
import re
import uuid
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from datetime import date, datetime, timedelta, timezone
from typing import Any, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field, ValidationError, field_validator

from app import auth, live_config, store
from app.config import allow_stubs, require
from app.domains import is_official
from app.integrations import clickhouse, gemini, tavily, vonage
from app.models import CASE_ID, ChecklistItem, Source

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api")

MAX_IMAGE_BYTES = 6 * 1024 * 1024        # decoded upload (a downscaled JPEG is ~0.3-0.8 MB; PDFs up to 6 MB)
MIME_TYPES = {"image/jpeg": (b"\xff\xd8\xff",), "image/png": (b"\x89PNG\r\n\x1a\n",),
              "image/webp": (b"RIFF",), "application/pdf": (b"%PDF-",)}
MODEL = "gemini-3.5-flash"
GEMINI_BUDGET_S = 14.0
SOURCES_BUDGET_S = 4.0
LETTERS_MAX = 20                         # letters per case
POST_DAYS = 4                            # Bekanntgabefiktion since 1 Jan 2025 (was 3 days before)
BERLIN = ZoneInfo("Europe/Berlin")
SMS_PER_CASE_PER_DAY = 3                 # confirmation SMS per case (the SMS pumping rule)

LETTER_TYPES = ("Bescheid", "Mahnung", "Zahlungsaufforderung", "Aufforderung", "Termin", "Anhörung",
                "Rundfunkbeitrag", "Erinnerung", "Information", "Other")
ACTIONS = ("widerspruch", "pay", "send_documents", "appear", "reply", "other", "none")
ACTION_LABEL = {"widerspruch": "file an objection (Widerspruch)", "pay": "pay", "send_documents": "send documents",
                "appear": "go to the appointment", "reply": "reply", "other": "act", "none": ""}
SHORT_ACTION = {"widerspruch": "object", "pay": "pay", "send_documents": "send papers", "appear": "appointment",
                "reply": "reply", "other": "act", "none": "note"}

# Laws: what the computed deadline cites. Official text on gesetze-im-internet.de (found via Tavily; these known
# addresses are only used when Tavily does not answer in time, and they are the official pages themselves).
LAW = {
    "general": ("§ 41 Abs. 2 VwVfG", "§ 41 VwVfG Bekanntgabe des Verwaltungsaktes",
                "https://www.gesetze-im-internet.de/vwvfg/__41.html"),
    "social": ("§ 37 Abs. 2 SGB X", "§ 37 SGB X Bekanntgabe des Verwaltungsaktes",
               "https://www.gesetze-im-internet.de/sgb_10/__37.html"),
    "tax": ("§ 122 Abs. 2 AO", "§ 122 AO Bekanntgabe des Verwaltungsakts",
            "https://www.gesetze-im-internet.de/ao_1977/__122.html"),
}
WEEKEND_RULE = {"general": "§ 31 Abs. 3 VwVfG", "social": "§ 26 Abs. 3 SGB X", "tax": "§ 108 Abs. 3 AO"}

_pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="letters")


# ---------------------------------------------------------------- models

class LetterRequest(BaseModel):
    image: str = Field(min_length=100, max_length=MAX_IMAGE_BYTES * 4 // 3 + 64, description="base64 (no data: URL)")
    mime: Literal["image/jpeg", "image/png", "image/webp", "application/pdf"] = "image/jpeg"
    case_id: str | None = Field(None, pattern=CASE_ID)
    language: str | None = Field(None, max_length=5)


class RelativePeriod(BaseModel):
    amount: int = Field(ge=1, le=365)
    unit: Literal["days", "weeks", "months"]
    starts: Literal["bekanntgabe", "zugang", "letter_date", "other"] = "bekanntgabe"
    quote: str = Field("", max_length=300)


class NextStepOut(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    detail: str = Field("", max_length=600)


class LetterExtract(BaseModel):
    """What Gemini must return (validated; anything else -> 502)."""
    is_letter: bool = True
    sender_office: str = Field("", max_length=160)
    law_area: Literal["general", "social", "tax"] = "general"
    letter_type: str = "Other"
    subject: str = Field("", max_length=200)
    letter_date: str | None = None
    key_facts: list[str] = Field(default_factory=list, max_length=8)
    deadline_date: str | None = None
    deadline_relative: RelativePeriod | None = None
    deadline_action: str = "none"
    deadline_action_text: str = Field("", max_length=200)
    amount_eur: float | None = Field(None, ge=0, le=10_000_000)
    reference_number: str | None = Field(None, max_length=80)
    explanation: str = Field("", max_length=1500)
    next_steps: list[NextStepOut] = Field(default_factory=list, max_length=6)
    consult_advice: bool = False
    advice_reason: str | None = Field(None, max_length=300)
    language: str = Field("en", max_length=5)

    @field_validator("letter_type")
    @classmethod
    def _type(cls, v: str) -> str:
        return v if v in LETTER_TYPES else "Other"

    @field_validator("deadline_action")
    @classmethod
    def _action(cls, v: str) -> str:
        return v if v in ACTIONS else "other"

    @field_validator("letter_date", "deadline_date")
    @classmethod
    def _iso(cls, v: str | None) -> str | None:
        return v if v and _parse_date(v) else None

    @field_validator("key_facts")
    @classmethod
    def _facts(cls, v: list[str]) -> list[str]:
        return [f.strip()[:240] for f in v if isinstance(f, str) and f.strip()]


# ---------------------------------------------------------------- masking

_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){2,7}(?:[ ]?[A-Z0-9]{1,4})?\b")
_STEUER_ID = re.compile(r"(?<!\d)(?<!\d[.,])\d{2}[ ]?\d{3}[ ]?\d{3}[ ]?\d{3}(?!\d|[.,]\d)")                 # 11 digits
_SV_NR = re.compile(r"\b\d{2}[ ]?\d{6}[ ]?[A-Z][ ]?\d{3}\b")                                        # Rentenvers.-Nr.
_PASSPORT = re.compile(r"\b(?=[CFGHJKLMNPRTVWXYZ0-9]{9}\b)(?=\w*\d)(?=\w*[CFGHJKLMNPRTVWXYZ])"
                       r"[CFGHJKLMNPRTVWXYZ][CFGHJKLMNPRTVWXYZ0-9]{8}\b")
_LONG_NUMBER = re.compile(r"(?<!\d)(?<!\d[.,])\d(?:[ /-]?\d){9,}(?!\d|[.,]\d)")       # any other 10+ digit number


def _keep_tail(s: str, keep: int = 3) -> str:
    plain = re.sub(r"[\s/-]", "", s)
    return "•••" + plain[-keep:] if len(plain) > keep else "•••"


def mask_text(text: str) -> str:
    """Mask IBAN, Steuer-ID, social insurance, passport / ID-card numbers and other long numbers in free text."""
    if not text:
        return text
    for rx in (_IBAN, _SV_NR, _PASSPORT, _STEUER_ID, _LONG_NUMBER):
        text = rx.sub(lambda m: _keep_tail(m.group(0)), text)
    return text


def mask_reference(ref: str | None) -> str | None:
    """A reference / customer number is never shown in full: only its last 3 characters."""
    if not ref or not ref.strip():
        return None
    return _keep_tail(ref.strip())


def _ref_pattern(ref: str | None) -> re.Pattern | None:
    """The reference number as printed, tolerant of spaces / dashes / slashes between its characters."""
    chars = re.sub(r"[\s/.-]", "", ref or "")
    if len(chars) < 4:
        return None
    return re.compile(r"[\s/.-]?".join(re.escape(c) for c in chars), re.IGNORECASE)


def mask_extract(x: LetterExtract) -> LetterExtract:
    d = x.model_dump()
    ref = _ref_pattern(d.get("reference_number"))
    masked_ref = mask_reference(d.get("reference_number")) or "•••"

    def m(text: str) -> str:
        if ref is not None:   # Gemini sometimes repeats the file number in a step ("quote Aktenzeichen ...")
            text = ref.sub(masked_ref, text)
        return mask_text(text)
    for k in ("sender_office", "subject", "deadline_action_text", "explanation", "advice_reason"):
        if d.get(k):
            d[k] = m(d[k])
    d["key_facts"] = [m(f) for f in d["key_facts"]]
    d["next_steps"] = [{"title": m(s["title"]), "detail": m(s["detail"])} for s in d["next_steps"]]
    if d.get("deadline_relative"):
        d["deadline_relative"]["quote"] = m(d["deadline_relative"]["quote"])
    d["reference_number"] = mask_reference(d.get("reference_number"))
    return LetterExtract(**d)


# ---------------------------------------------------------------- deadlines

def _parse_date(v: str) -> date | None:
    try:
        return date.fromisoformat(v[:10])
    except (TypeError, ValueError):
        return None


def _easter(year: int) -> date:
    """Gregorian Easter Sunday (anonymous Gregorian algorithm)."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l_ = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l_) // 451
    month = (h + l_ - 7 * m + 114) // 31
    day = (h + l_ - 7 * m + 114) % 31 + 1
    return date(year, month, day)


def holidays(year: int) -> set[date]:
    """Nationwide public holidays (Land holidays such as 8 March in Berlin are not included: earlier is safer)."""
    e = _easter(year)
    return {date(year, 1, 1), e - timedelta(days=2), e + timedelta(days=1), date(year, 5, 1), e + timedelta(days=39),
            e + timedelta(days=50), date(year, 10, 3), date(year, 12, 25), date(year, 12, 26)}


def next_working_day(d: date) -> date:
    while d.weekday() >= 5 or d in holidays(d.year):
        d += timedelta(days=1)
    return d


def add_months(d: date, n: int) -> date:
    """§ 188 Abs. 2/3 BGB: same day number n months later; if that month is shorter, its last day."""
    y, m = divmod(d.month - 1 + n, 12)
    year, month = d.year + y, m + 1
    last = (date(year + (month == 12), month % 12 + 1, 1) - timedelta(days=1)).day
    return date(year, month, min(d.day, last))


def compute_deadline(rel: RelativePeriod, letter_date: date | None, law_area: str = "general",
                     today: date | None = None) -> tuple[date, list[str]]:
    """Deadline from a relative period, with the reasoning as short English lines (shown in the UI)."""
    today = today or datetime.now(BERLIN).date()
    law, _, _ = LAW.get(law_area, LAW["general"])
    why: list[str] = []
    if letter_date is None:
        start = today
        why.append(f"The letter date is not readable, so we count from today ({start.isoformat()}).")
    elif rel.starts in ("bekanntgabe", "zugang"):
        start = letter_date + timedelta(days=POST_DAYS)
        why.append(f"Letter dated {letter_date.isoformat()}: by law it counts as delivered on the 4th day after "
                   f"posting, {start.isoformat()} ({law}). If it reached you later, count from that day.")
    else:
        start = letter_date
        why.append(f"Counted from the letter date, {letter_date.isoformat()}.")
    if rel.unit == "months":
        end = add_months(start, rel.amount)
    elif rel.unit == "weeks":
        end = start + timedelta(weeks=rel.amount)
    else:
        end = start + timedelta(days=rel.amount)
    unit = rel.unit if rel.amount != 1 else rel.unit[:-1]
    why.append(f"+ {rel.amount} {unit} = {end.isoformat()} (§ 188 BGB).")
    moved = next_working_day(end)
    if moved != end:
        why.append(f"That is a weekend or public holiday, so the deadline moves to the next working day, "
                   f"{moved.isoformat()} ({WEEKEND_RULE.get(law_area, WEEKEND_RULE['general'])}).")
    return moved, why


def due_label(d: date, action: str) -> str:
    verb = {"pay": "pay", "appear": "on", "widerspruch": "object", "send_documents": "send"}.get(action, "reply")
    when = f"{d.day} {d.strftime('%b')}"
    return f"{verb} {when}" if verb == "on" else f"{verb} by {when}"


# ---------------------------------------------------------------- Gemini vision

PROMPT = """You read a photo or PDF of an official letter a person received from a German office (Behörde,
Jobcenter, Finanzamt, Familienkasse, Ausländerbehörde, Bürgeramt, Beitragsservice, Krankenkasse, court, ...).
Some areas may be blacked out by the person for privacy: ignore them.
Extract strictly what the letter says. Never invent a date, amount, office or law that is not in the letter.

Rules:
- is_letter: false if the image is not a letter or document from an office or company (then leave the rest empty).
- deadline_date: ONLY a calendar date that the letter itself states for the main required action (YYYY-MM-DD).
- deadline_relative: when the letter only gives a period (e.g. "innerhalb eines Monats nach Bekanntgabe" in the
  Rechtsbehelfsbelehrung, "binnen 2 Wochen nach Zugang"): amount + unit + what it counts from, plus the exact quote.
  Use it when there is no explicit date for the main action.
- deadline_action: what must happen by the deadline. widerspruch = object to a decision; pay; send_documents;
  appear = attend an appointment/hearing; reply; other; none = purely informational.
- law_area: social = SGB offices (Jobcenter, Sozialamt, Krankenkasse, Rentenversicherung, Elterngeldstelle,
  Agentur für Arbeit); tax = Finanzamt, Familienkasse (Kindergeld); general = everything else (Bürgeramt,
  Ausländerbehörde, Beitragsservice / Rundfunkbeitrag, Ordnungsamt, ...).
- PRIVACY: never copy an IBAN, tax ID (Steuer-ID), social insurance number, passport or ID card number, or the
  person's name or address into any field. reference_number: the office's file / customer number (Aktenzeichen,
  Beitragsnummer, Kundennummer) as printed; it is masked before anyone sees it. Do NOT repeat it in any other
  field: write "your reference number (Aktenzeichen)" instead.
- explanation: 2-4 short sentences in {lang}, plain language a newcomer understands: who wrote, what they want,
  what happens if the person does nothing. Name German terms once in brackets.
- next_steps: 2-5 concrete steps in {lang}, most urgent first, each with a short title (max 8 words) and a detail.
- consult_advice: true when the person may want to object (Widerspruch), the amount is large or unclear, or there
  is a hearing (Anhörung); advice_reason in {lang} names a free option (e.g. Beratungsstelle, Verbraucherzentrale,
  Sozialberatung, Mieterverein).
- key_facts: up to 6 short facts in {lang} (amount, period, what is missing, appointment place/time).
- language: the ISO code of the language you wrote explanation and next_steps in."""

SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "is_letter": {"type": "BOOLEAN"},
        "sender_office": {"type": "STRING"},
        "law_area": {"type": "STRING", "enum": ["general", "social", "tax"]},
        "letter_type": {"type": "STRING", "enum": list(LETTER_TYPES)},
        "subject": {"type": "STRING"},
        "letter_date": {"type": "STRING", "nullable": True, "description": "YYYY-MM-DD"},
        "key_facts": {"type": "ARRAY", "items": {"type": "STRING"}},
        "deadline_date": {"type": "STRING", "nullable": True, "description": "YYYY-MM-DD, only if printed"},
        "deadline_relative": {"type": "OBJECT", "nullable": True, "properties": {
            "amount": {"type": "INTEGER"},
            "unit": {"type": "STRING", "enum": ["days", "weeks", "months"]},
            "starts": {"type": "STRING", "enum": ["bekanntgabe", "zugang", "letter_date", "other"]},
            "quote": {"type": "STRING"}}, "required": ["amount", "unit", "starts"]},
        "deadline_action": {"type": "STRING", "enum": list(ACTIONS)},
        "deadline_action_text": {"type": "STRING"},
        "amount_eur": {"type": "NUMBER", "nullable": True},
        "reference_number": {"type": "STRING", "nullable": True},
        "explanation": {"type": "STRING"},
        "next_steps": {"type": "ARRAY", "items": {"type": "OBJECT", "properties": {
            "title": {"type": "STRING"}, "detail": {"type": "STRING"}}, "required": ["title", "detail"]}},
        "consult_advice": {"type": "BOOLEAN"},
        "advice_reason": {"type": "STRING", "nullable": True},
        "language": {"type": "STRING"},
    },
    "required": ["is_letter", "sender_office", "law_area", "letter_type", "subject", "deadline_action",
                 "explanation", "next_steps", "consult_advice", "language"],
}

LANG_NAMES = {"en": "English", "de": "German", "uk": "Ukrainian", "ar": "Arabic", "ru": "Russian", "tr": "Turkish",
              "es": "Spanish", "fr": "French"}


def letter_model() -> str:
    return live_config.model("letter", MODEL)


def _stub_extract(language: str) -> dict:
    """No GEMINI_API_KEY and stubs allowed (dev/tests): a fixed, clearly labelled sample result."""
    return {"is_letter": True, "sender_office": "ARD ZDF Deutschlandradio Beitragsservice (stub)",
            "law_area": "general", "letter_type": "Rundfunkbeitrag", "subject": "Zahlungsaufforderung (stub)",
            "letter_date": None, "key_facts": ["Amount due: 55.08 EUR (stub)"],
            "deadline_date": None,
            "deadline_relative": {"amount": 2, "unit": "weeks", "starts": "zugang", "quote": "stub"},
            "deadline_action": "pay", "deadline_action_text": "Pay the open amount", "amount_eur": 55.08,
            "reference_number": "123456789", "explanation": "Stub answer: GEMINI_API_KEY is not set.",
            "next_steps": [{"title": "Pay the amount", "detail": "stub"},
                           {"title": "Keep the receipt", "detail": "stub"}],
            "consult_advice": False, "advice_reason": None, "language": language}


def extract(data: bytes, mime: str, language: str | None) -> tuple[LetterExtract, str]:
    """Run Gemini vision on the letter. Returns (validated extract, mode). Raises HTTPException 502/503."""
    lang = LANG_NAMES.get((language or "").lower()[:2])
    lang_text = lang or "the language the person most likely reads (the UI language: English if unsure)"
    key = require("GEMINI_API_KEY", "Gemini", True)
    if not key:
        return LetterExtract(**_stub_extract(language or "en")), "stub (GEMINI_API_KEY missing)"
    payload = {
        "contents": [{"role": "user", "parts": [
            {"text": PROMPT.replace("{lang}", lang_text) + f"\nToday is {datetime.now(BERLIN).date().isoformat()}."},
            {"inline_data": {"mime_type": mime, "data": base64.b64encode(data).decode("ascii")}},
        ]}],
        "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json", "responseSchema": SCHEMA,
                             "mediaResolution": "MEDIA_RESOLUTION_HIGH"},
    }
    model = letter_model()
    try:
        raw = gemini._call_gemini(key, payload, budget=GEMINI_BUDGET_S,
                                  models=(model, gemini.FALLBACK_MODEL) if model != gemini.FALLBACK_MODEL else (model,))
    except HTTPException as e:
        if e.status_code == 400 and "mediaResolution" in str(e.detail):
            payload["generationConfig"].pop("mediaResolution")
            raw = gemini._call_gemini(key, payload, budget=GEMINI_BUDGET_S, models=(model,))
        else:
            raise HTTPException(503, "Reading the letter failed (Gemini). Please try again.") from e
    finally:
        payload.clear()   # the only other copy of the image: drop it right away
    try:
        return LetterExtract(**raw), "live"
    except (ValidationError, TypeError) as e:
        log.warning("letter extract did not match the schema: %s", type(e).__name__)
        raise HTTPException(502, "Could not read this letter clearly. Please try a sharper photo.") from e


# ---------------------------------------------------------------- sources (Tavily, official domains only)

def _law_source(law_area: str) -> Source | None:
    _, query, known = LAW.get(law_area, LAW["general"])
    try:
        pages = tavily.search_domains(query, ["gesetze-im-internet.de"], max_results=3)
    except Exception as e:   # no key, timeout, quota: fall back to the official page itself
        log.info("law source lookup failed: %s", type(e).__name__)
        pages = []
    want = known.rsplit("/", 2)[-2]   # e.g. "vwvfg": prefer the page of that law
    page = next((p for p in pages if want in p.url), None)
    if page:
        return Source(title=page.title[:120], url=page.url, as_of=page.as_of, official=True)
    return Source(title=query, url=known, as_of=date.today().isoformat(), official=True)


def _office_sources(x: LetterExtract) -> list[Source]:
    office = re.sub(r"\(stub\)", "", x.sender_office).strip()
    if not office:
        return []
    query = f"{office} {x.letter_type if x.letter_type != 'Other' else ''} {x.subject}".strip()[:200]
    try:
        pages = tavily.search_official(query, max_results=5)
    except Exception as e:
        log.info("office source lookup failed: %s", type(e).__name__)
        return []
    def rank(p) -> int:   # service / contact pages first; press releases and PDF fact sheets last
        u = p.url.lower()
        return (2 if re.search(r"presse|press|archiv|news|aktuelles", u) else 0) + (1 if u.endswith(".pdf") else 0)
    official = [p for p in pages if is_official(p.url)]
    return [Source(title=p.title[:120], url=p.url, as_of=p.as_of, official=True)
            for p in sorted(official, key=rank)][:2]


def find_sources(x: LetterExtract, relative: bool) -> tuple[list[Source], Source | None]:
    """(office pages, law page) within SOURCES_BUDGET_S; whatever is late is left out (never invented)."""
    f_office = _pool.submit(_office_sources, x)
    f_law = _pool.submit(_law_source, x.law_area) if relative else None
    try:
        office = f_office.result(timeout=SOURCES_BUDGET_S)
    except (FutureTimeout, Exception):
        office = []
    law = None
    if f_law is not None:
        try:
            law = f_law.result(timeout=SOURCES_BUDGET_S)
        except (FutureTimeout, Exception):
            law = Source(title=LAW[x.law_area][1], url=LAW[x.law_area][2], as_of=date.today().isoformat())
    return office, law


# ---------------------------------------------------------------- building the branch

def build_letter(x: LetterExtract, today: date | None = None) -> dict:
    """The stored letter record: masked fields + the computed deadline (no image, no raw text)."""
    today = today or datetime.now(BERLIN).date()
    deadline, why, kind = None, [], None
    if x.deadline_date:
        deadline, kind = _parse_date(x.deadline_date), "stated"
        why.append(f"The letter states the date {x.deadline_date}.")
    elif x.deadline_relative:
        deadline, why = compute_deadline(x.deadline_relative, _parse_date(x.letter_date or ""), x.law_area, today)
        kind = "computed"
    return {
        "id": uuid.uuid4().hex[:6],
        "sender_office": x.sender_office, "letter_type": x.letter_type, "subject": x.subject,
        "letter_date": x.letter_date, "law_area": x.law_area,
        "key_facts": x.key_facts, "amount_eur": x.amount_eur, "reference_masked": x.reference_number,
        "deadline": deadline.isoformat() if deadline else None, "deadline_kind": kind, "deadline_why": why,
        "deadline_action": x.deadline_action, "deadline_action_text": x.deadline_action_text,
        "deadline_quote": x.deadline_relative.quote if x.deadline_relative else "",
        "explanation": x.explanation, "next_steps": [s.model_dump() for s in x.next_steps][:5],
        "consult_advice": x.consult_advice, "advice_reason": x.advice_reason, "language": x.language,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def letter_items(letter: dict, office: list[Source], law: Source | None) -> list[ChecklistItem]:
    """Letter node (deadline chip) + its next steps as a branch: letter -> step 1 -> step 2 ... (+ advice)."""
    lid = letter["id"]
    d = _parse_date(letter["deadline"] or "")
    label = due_label(d, letter["deadline_action"]) if d else "read"
    srcs = office + ([law] if law else [])
    name = letter["letter_type"] if letter["letter_type"] != "Other" else "Letter"
    who = letter["sender_office"] or "an office"
    detail = letter["explanation"]
    if letter["deadline_why"]:
        detail += "\n\nDeadline: " + " ".join(letter["deadline_why"])
    root = ChecklistItem(id=f"letter-{lid}", title=f"{name}: {who}"[:60], detail=detail, due=letter["deadline"],
                         due_label=label, sources=srcs, depends_on=[], documents=[], kind="letter", letter_id=lid)
    items = [root]
    prev = root.id
    steps = letter["next_steps"] or [{"title": ACTION_LABEL.get(letter["deadline_action"], "act").capitalize(),
                                      "detail": letter["deadline_action_text"]}]
    for k, s in enumerate(steps[:5], 1):
        first = k == 1 and letter["deadline_action"] != "none"
        items.append(ChecklistItem(
            id=f"letter-{lid}-s{k}", title=s["title"][:90], detail=s["detail"] or s["title"],
            due=letter["deadline"] if first else None, due_label=label if first and d else "",
            sources=office, depends_on=[prev], kind="letter_step", letter_id=lid))
        prev = items[-1].id
    if letter["consult_advice"]:
        items.append(ChecklistItem(
            id=f"letter-{lid}-advice", title="Get free advice first",
            detail=letter["advice_reason"] or "A counselling service (Beratungsstelle) can check the letter "
                                              "with you before the deadline.",
            due=None, due_label="before the deadline" if d else "", sources=office, depends_on=[root.id],
            kind="letter_step", letter_id=lid))
    return items


def reminders_for(letter: dict, now: datetime | None = None) -> list[dict]:
    """Deadline -3 and -1 days at 09:00 Berlin (only those still in the future)."""
    d = _parse_date(letter.get("deadline") or "")
    if not d:
        return []
    now = now or datetime.now(timezone.utc)
    what = SHORT_ACTION.get(letter["deadline_action"], "act")
    office = (letter.get("sender_office") or "your letter")[:40]
    out = []
    for days in (3, 1):
        at = datetime(d.year, d.month, d.day, 9, 0, tzinfo=BERLIN) - timedelta(days=days)
        if at.astimezone(timezone.utc) > now:
            left = "tomorrow" if days == 1 else f"in {days} days"
            out.append({"send_at": at.isoformat(), "status": "scheduled", "letter_id": letter["id"],
                        "text": f"BureauCat: deadline {left} ({d.day} {d.strftime('%b')}): {what} - {office}."})
    return out


def confirmation_text(letter: dict) -> str:
    d = _parse_date(letter.get("deadline") or "")
    if not d:
        return "BureauCat: Got it. Your letter is on your plan (no deadline found)."
    verb = {"pay": "pay", "appear": "appointment on", "widerspruch": "object by"}.get(letter["deadline_action"],
                                                                                       "reply by")
    by = "" if verb.endswith(("on", "by")) else " by"
    return f"BureauCat: Got it: {verb}{by} {d.day} {d.strftime('%b')}. We'll remind you 3 days and 1 day before."


def _send_confirmation(case_id: str, phone: str, letter: dict) -> str:
    """One SMS right away, only for a verified phone and within SMS_PER_CASE_PER_DAY."""
    day = datetime.now(timezone.utc).strftime("%Y%m%d")
    if store.incr(f"letter-sms:{case_id}:{day}", 2 * 86400) > SMS_PER_CASE_PER_DAY:
        return "rate_limited"
    try:
        return "sent" if vonage.send_sms(phone, confirmation_text(letter)) else "failed"
    except Exception as e:
        log.warning("letter confirmation SMS failed: %s", type(e).__name__)
        return "failed"


# ---------------------------------------------------------------- endpoint

def _decode(body: LetterRequest) -> bytes:
    try:
        data = base64.b64decode(body.image, validate=True)
    except (binascii.Error, ValueError) as e:
        raise HTTPException(400, "The image could not be read. Please try again.") from e
    if len(data) > MAX_IMAGE_BYTES:
        raise HTTPException(413, "The file is too large (max 6 MB). A photo is enough.")
    if not any(data.startswith(m) for m in MIME_TYPES[body.mime]):
        raise HTTPException(415, "Please send a photo (JPEG/PNG) or a PDF of the letter.")
    return data


def _check_access(case: dict, token: str | None) -> None:
    cid = case["case_id"]
    if auth.valid(cid, token):
        return
    if auth.valid_owner(cid, token) and not case.get("phone"):
        return
    raise HTTPException(401, "verify by SMS code first" if case.get("phone") else "not your case")


@router.post("/letters")
def snap_letter(body: LetterRequest, authorization: str | None = Header(None)) -> dict:
    if not live_config.flag("snap_letter"):
        raise HTTPException(503, "Snap a letter is turned off right now.", headers={"X-Planned-Unavailable": "1"})
    msg = live_config.maintenance()
    if msg:
        raise HTTPException(503, msg, headers={"X-Planned-Unavailable": "1"})
    token = authorization.removeprefix("Bearer ").strip() if authorization else None
    case = None
    if body.case_id:
        from app.api import _case  # waits briefly for a case written right after its answer
        case = _case(body.case_id)
        _check_access(case, token)
        if len(case.get("letters") or []) >= LETTERS_MAX:
            raise HTTPException(409, f"This case already has {LETTERS_MAX} letters. Start a new case.")

    data = _decode(body)
    try:
        x, mode = extract(data, body.mime, body.language)
    finally:
        del data                       # the image is never stored: drop the last reference now
        body.image = ""
    if not x.is_letter:
        raise HTTPException(422, "This does not look like a letter from an office. Try another photo.")
    x = mask_extract(x)
    letter = build_letter(x)
    office, law = find_sources(x, relative=letter["deadline_kind"] == "computed")
    items = letter_items(letter, office, law)
    item_dicts = [i.model_dump() for i in items]
    title = f"Letter: {x.letter_type if x.letter_type != 'Other' else (x.subject or 'from an office')}"[:120]
    sms = {"confirmation": "no_phone", "reminders": 0}

    if case is None:
        situation = {"service": "letter", "topic": title, "language": x.language or body.language or "en",
                     "needs_city": False}
        case_id = clickhouse.create_case({"situation": situation, "checklist": item_dicts, "form_id": None,
                                          "letters": [letter], "goal": title, "answer": x.explanation})
        owner_token = auth.issue_owner(case_id)
        checklist = item_dicts
        answer = x.explanation
        sit = situation
    else:
        case_id = case["case_id"]
        checklist = list(case.get("checklist") or []) + item_dicts
        changes: dict[str, Any] = {"checklist": checklist, "letters": list(case.get("letters") or []) + [letter]}
        verified = bool(case.get("phone")) and bool(case.get("phone_verified"))
        if verified:
            new = reminders_for(letter)
            changes["reminders"] = list(case.get("reminders") or []) + new
            sms["reminders"] = len(new)
        elif case.get("phone"):
            sms["confirmation"] = "not_verified"
        clickhouse.update_case(case_id, **changes)
        if verified:
            sms["confirmation"] = _send_confirmation(case_id, case["phone"], letter)
        owner_token = None
        answer = case.get("answer") or ""
        sit = case.get("situation") or {}
    log.info("letter read: type=%s deadline=%s kind=%s mode=%s", letter["letter_type"], letter["deadline"],
             letter["deadline_kind"], mode)
    return {
        "case_id": case_id, "new_case": case is None, "owner_token": owner_token,
        "letter": letter, "new_item_ids": [i.id for i in items], "checklist": checklist,
        "situation": sit, "answer": answer, "sms": sms,
        "mode": {"gemini": mode, "tavily": tavily.mode(), "clickhouse": clickhouse.mode(),
                 "vonage": vonage.mode()},
        "stub": mode != "live" and allow_stubs(),
    }

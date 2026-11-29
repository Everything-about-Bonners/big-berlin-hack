"""Gemini: understands the user's message (-> Situation) and writes the sourced checklist from
official pages. Owner: lane:core.
PRIVACY RULE: never pass a field marked sensitive in the form schema to any function here."""

import functools
import json
import os
import re
import time
from collections.abc import Callable
from datetime import date
from pathlib import Path

import httpx
from fastapi import HTTPException

from app import i18n, live_config
from app.config import TIMEOUT_S, key_mode, require
from app.domains import is_official
from app.forms import load_schema
from app.integrations import stub_data
from app.integrations.tavily import Page
from app.models import ChecklistItem, Situation, Source
from app.providers import InstrumentedClient, record_tokens

IMPLEMENTED = True
MODEL = "gemini-3.5-flash"
FALLBACK_MODEL = "gemini-3.8-flash"     # retried once if the main model is slow or overloaded
ATTEMPTS = ((MODEL, 40.0), (FALLBACK_MODEL, 25.0))
# understand() is a small extraction task: the lite model answers in ~0.6 s (3.5-flash with thinking: ~4.5 s).
UNDERSTAND_MODEL = os.environ.get("GEMINI_UNDERSTAND_MODEL", "gemini-3.5-flash-lite")
# Thinking off (or as low as the model allows). Measured on the VM for understand(): 3.5-flash 4.3 s -> 1.0 s,
# 3.8-flash 7.1 s -> 2.0 s. 3.5-flash-lite rejects thinkingBudget=0 but accepts thinkingLevel=minimal;
# 3.8-flash rejects "minimal". Unknown models get no thinkingConfig. A 400 about thinking retries without it.
THINKING: dict[str, dict] = {
    "gemini-3.5-flash": {"thinkingBudget": 0},
    "gemini-3.8-flash": {"thinkingBudget": 0},
    "gemini-3.5-flash-lite": {"thinkingLevel": "minimal"},
    "gemini-3.1-flash-lite": {"thinkingBudget": 0},
    "gemini-2.5-flash": {"thinkingBudget": 0},
}


def answer_model() -> str:
    """Model for answers: the admin's live setting (app/live_config.py), else MODEL."""
    return live_config.model("answer", MODEL)


def understand_model() -> str:
    """Model for understanding the question: the admin's live setting, else UNDERSTAND_MODEL."""
    return live_config.model("understand", UNDERSTAND_MODEL)


API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
MAX_PAGES = 4               # pages passed to the checklist prompt
PAGE_CHARS = 1500           # most relevant characters kept per page

# One pooled client for the whole process (keep-alive saves the TLS handshake on every call). Thread-safe.
# Wrapped: backpressure (semaphore), circuit breaker, daily cap, latency/token metrics (app/providers.py).
_client = InstrumentedClient("gemini", httpx.Client(
    timeout=TIMEOUT_S, limits=httpx.Limits(max_connections=32, max_keepalive_connections=16, keepalive_expiry=120)))

_CITY = r"([A-ZÄÖÜ][a-zäöüß]+(?:[ -][A-ZÄÖÜ][a-zäöüß]+)?)"

@functools.lru_cache(maxsize=1)
def _get_amtshelfer_rules() -> str:
    path = Path(__file__).parent.parent.parent / "docs" / "amtshelfer.md"
    try:
        return path.read_text(encoding="utf-8")
    except Exception as e:
        from app.log import log_structured
        log_structured("warn", 200, f"Failed to read amtshelfer.md: {e}", "gemini")
        return ""


def _src(p: Page) -> Source:
    return Source(title=p.title, url=p.url, as_of=p.as_of, official=is_official(p.url))


def mode() -> str:
    return key_mode(IMPLEMENTED, "GEMINI_API_KEY")


def _call_gemini(key: str, payload: dict, budget: float = 25.0, fast: bool = False,
                 models: tuple[str, ...] | None = None) -> dict:
    """Main model then one retry on a fallback model, within the given budget. Raises HTTPException(503).
    models overrides the (main, fallback) pair, e.g. (UNDERSTAND_MODEL, MODEL)."""
    start = time.monotonic()
    last: HTTPException | None = None

    if models:
        attempts = [(m, budget * 0.6 if i < len(models) - 1 else budget) for i, m in enumerate(models)]
    elif fast:
        attempts = [
            (answer_model(), budget)
        ]
    else:
        attempts = [
            (answer_model(), budget * 0.6),
            (FALLBACK_MODEL, budget)
        ]
    for model, max_t in attempts:
        rem = budget - (time.monotonic() - start)
        if rem <= 0.5:
            break
        try:
            return _call_model(key, payload, model, min(rem, max_t))
        except HTTPException as e:
            last = e
            if e.status_code < 500:
                raise
    raise last or HTTPException(status_code=503, detail="Gemini API timeout")


def _with_thinking(payload: dict, model: str) -> dict:
    """Copy of payload with this model's thinkingConfig (thinking off / minimal)."""
    tc = THINKING.get(model)
    if not tc:
        return payload
    return {**payload, "generationConfig": {**payload.get("generationConfig", {}), "thinkingConfig": tc}}


def _post_model(key: str, payload: dict, model: str, timeout: float) -> httpx.Response:
    # Key goes in a header, never the URL: httpx error messages include the URL.
    url = f"{API_BASE}/{model}:generateContent"
    headers = {"x-goog-api-key": key}
    resp = _client.post(url, json=_with_thinking(payload, model), headers=headers, timeout=timeout)
    if resp.status_code == 400 and "thinking" in resp.text.lower() and model in THINKING:
        resp = _client.post(url, json=payload, headers=headers, timeout=timeout)  # model rejects the config
    return resp


def _call_model(key: str, payload: dict, model: str, timeout: float) -> dict:
    try:
        resp = _post_model(key, payload, model, timeout)
        if resp.status_code != 200:
            raise HTTPException(status_code=503, detail=f"Gemini API error: {resp.status_code} {resp.text[:500]}")
        data = resp.json()
        if "candidates" not in data or not data["candidates"]:
            raise HTTPException(status_code=503, detail="Gemini API returned no candidates")
        parts = data["candidates"][0]["content"]["parts"]
        text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
        return json.loads(text)
    except httpx.RequestError as e:
        raise HTTPException(status_code=503, detail=f"Gemini API request failed: {e}") from e
    except json.JSONDecodeError as e:
        raise HTTPException(status_code=503, detail=f"Gemini API returned invalid JSON: {e}") from e
    except KeyError as e:
        raise HTTPException(status_code=503, detail=f"Gemini API returned unexpected structure: {e}") from e


def understand(message: str, today: date | None = None, timeout: float = 25.0) -> Situation:
    """Turn free text (any language) into a Situation."""
    key = require("GEMINI_API_KEY", "Gemini", IMPLEMENTED)
    types = live_config.enabled_case_types()
    if IMPLEMENTED and key:
        schema = {
            "type": "OBJECT",
            "properties": {
                "service": {"type": "STRING", "enum": [t["id"] for t in types] + ["other", "out_of_scope"]},
                "topic": {"type": "STRING", "description": "The user's actual goal in a few English words"},
                "from_city": {"type": "STRING", "nullable": True,
                              "description": "City the user comes from, in English (e.g. Bonn, Munich)"},
                "from_country": {"type": "STRING", "nullable": True,
                                 "description": "Country the user comes from, in English (e.g. Germany, "
                                                "Ukraine); infer it from a foreign city"},
                "to_city": {"type": "STRING", "nullable": True,
                            "description": "German city the user is moving to, in English (e.g. Berlin, Munich); "
                                           "null when they move abroad or name no destination"},
                "current_city": {"type": "STRING", "nullable": True,
                                 "description": "German city the user lives in now, in English (e.g. 'I live in "
                                                "Frankfurt' -> Frankfurt)"},
                "move_in_date": {"type": "STRING", "nullable": True, "description": "ISO date YYYY-MM-DD"},
                "people": {"type": "INTEGER"},
                "language": {"type": "STRING", "description": "ISO language code, e.g. en"},
                "parts": {"type": "ARRAY", "items": {"type": "STRING"},
                          "description": "The separate official procedures the user's goal needs, a few English "
                                         "words each, most important first, at most 4 (e.g. EU worker starting a "
                                         "job: 'address registration', 'tax ID', 'health insurance', 'social "
                                         "security number'; Ukrainian refugee under §24: 'residence permit §24 at "
                                         "Ausländerbehörde', 'address registration', 'Bürgergeld at Jobcenter', "
                                         "'integration course'; freelancer: 'tax registration at Finanzamt "
                                         "(ELSTER)', 'health insurance', 'trade licence if commercial'; non-EU "
                                         "skilled worker with a job offer: 'work visa or EU Blue Card', 'address "
                                         "registration', 'residence permit at Ausländerbehörde')"},
                "search_queries": {"type": "ARRAY", "items": {"type": "STRING"},
                                   "description": "1-3 short German web search queries with official terms, one per "
                                                  "part except address registration (e.g. 'Aufenthaltserlaubnis "
                                                  "§ 24 AufenthG Ausländerbehörde Leipzig', 'Bürgergeld beantragen "
                                                  "Jobcenter Leipzig', 'Integrationskurs BAMF'; job offer from "
                                                  "outside the EU: 'Blaue Karte EU Voraussetzungen Gehalt', 'Visum "
                                                  "Erwerbstätigkeit Fachkräfte'; leaving Germany: "
                                                  "'Abmeldung Wohnsitz Ausland Frankfurt'). Use the city when the "
                                                  "office is local."},
                "needs_registration": {"type": "BOOLEAN",
                                       "description": "true only when the goal needs a registered address "
                                                      "(Anmeldung) first: moving, arriving in Germany, opening a "
                                                      "bank account, benefits that need a Meldebescheinigung "
                                                      "(Bürgergeld, Wohngeld, Kindergeld), tax ID. false for health "
                                                      "insurance, Rundfunkbeitrag, marriage, Elterngeld, "
                                                      "citizenship, driving licence, leaving Germany, trade licence "
                                                      "and most other single procedures"},
                "needs_city": {"type": "BOOLEAN",
                               "description": "true when the answer depends on the local office of a city (Anmeldung, "
                                              "Ausländerbehörde, driving licence exchange, Gewerbe, Standesamt, "
                                              "Jobcenter); false for nationwide topics (citizenship requirements, "
                                              "health insurance, Rundfunkbeitrag, tax ID, visa, Elterngeld rules)"}
            },
            "required": ["service", "people", "language"]
        }
        
        date_context = ""
        if today:
            date_context = (f"Today is {today.isoformat()} (Europe/Berlin). If a move-in date has no year, "
                            "assume the most recent past occurrence, or the next one if it is within about 30 days. ")
        
        payload = {
            "contents": [{"parts": [{"text": message}]}],
            "generationConfig": {
                "responseMimeType": "application/json",
                "responseSchema": schema
            },
            "systemInstruction": {
                "parts": [{"text": "Extract the situation details from the user's message. "
                                   "In scope is ANY German bureaucracy or official procedure, "
                                   "for example Anmeldung, Kindergeld, "
                                   "Kinderzuschlag, Elterngeld, Wohngeld, Grundsicherungsgeld, Gewerbeanmeldung, tax, "
                                   "Rundfunkbeitrag, residence permit, BAföG, bank account, health insurance, "
                                   "driving licence. Use 'out_of_scope' ONLY for topics that are not bureaucracy "
                                   "(recipes, jokes, trivia, coding, homework). "
                                   + service_rules(types) +
                                   "Extract the cities (e.g., Bonn, Hamburg, Munich) from the user's message "
                                   "for from_city and to_city: "
                                   "from_city (where they come from, may be a country), to_city (German city they "
                                   "move to), current_city (German city they live in now). Never invent a city. "
                                   "A goal with several procedures lists each in parts. "
                                   f"Extract the move_in_date if present. {date_context}Determine the user's language. "
                                   "If people is not specified, default to 1."}]
            }
        }
        try:
            data = _call_gemini(key, payload, budget=timeout, models=(understand_model(), answer_model()))
            return Situation(**with_case_type(data, types))
        except HTTPException as e:
            from app.log import log_structured
            log_structured("warn", 200, f"fallback to regex parser: {e.detail}", "gemini")
            pass                      # Gemini unavailable: the regex parser below keeps the demo working

    m = re.search(rf"from {_CITY} to {_CITY}", message)
    from_loc = m.group(1) if m else None
    to_loc = m.group(2) if m else None
    if not to_loc:
        m_to = re.search(rf"\b(?i:to|in|nach|into)\s+{_CITY}", message)
        if m_to:
            to_loc = m_to.group(1)
    if not to_loc:
        known_cities = [
            "berlin", "münchen", "munich", "hamburg", "köln", "cologne", "frankfurt",
            "bonn", "dortmund", "karlsruhe", "münster", "dresden", "bremen", "bielefeld", "düsseldorf",
            "leipzig",
        ]
        low = message.lower()
        for c in known_cities:
            if re.search(rf"\b{re.escape(c)}\b", low):
                to_loc = c.title()
                break
    if to_loc:
        to_loc = re.sub(
            r"\s+(?:and|und|or|oder|with|mit|for|für|but|aber|because|weil)\b.*$",
            "",
            to_loc,
            flags=re.IGNORECASE,
        )
    service = classify(message)
    return Situation(service=service, topic=message[:120], from_city=from_loc, to_city=to_loc,
                     case_type=service if service in ("anmeldung", "bank_account", "kindergeld", "wohngeld") else None)


def classify(message: str) -> str:
    """Keyword fallback when Gemini is unavailable (a case type switched off in the admin dashboard = 'other')."""
    svc = _classify(message)
    if svc in ("other", "out_of_scope") or live_config.case_type(svc):
        return svc
    return "other"


def service_rules(types: list[dict]) -> str:
    """The understand prompt's list of case types (id = description, e.g. example questions)."""
    def one(t: dict) -> str:
        ex = "; ".join(f"“{e}”" for e in t["examples"][:3])
        return f"'{t['id']}' = {t['description'].rstrip('.')}" + (f" (e.g. {ex})" if ex else "")
    return ("service is the case type of what the user wants to get done: " + ", ".join(one(t) for t in types)
            + (", " if types else "") + "'other' = anything else. A goal that needs several procedures (e.g. "
            "starting a job, arriving in Germany, a refugee's first steps, starting as a freelancer) is 'other' with "
            "every procedure in parts, unless the user asks about exactly one of them. Never force a question into "
            "a type that does not fit"
            + (", never into 'anmeldung'" if any(t["id"] == "anmeldung" for t in types) else "") + ". ")


def with_case_type(data: dict, types: list[dict]) -> dict:
    """understand's JSON -> Situation fields: a configured type id becomes case_type; the four legacy ids stay the
    service, every other type is answered as service 'other' (so all existing guards apply)."""
    if not isinstance(data, dict):
        return data
    svc = data.get("service")
    if svc in {t["id"] for t in types}:
        data["case_type"] = svc
        data["service"] = svc if svc in ("anmeldung", "bank_account", "kindergeld", "wohngeld") else "other"
    elif svc not in ("other", "out_of_scope"):
        data["service"] = "other"
    return data


def _classify(message: str) -> str:
    t = message.lower()
    if re.search(r"\b(recipes?|cake|cook(ing)?|bake|joke|poem|song|weather|football|game)\b", t):
        return "out_of_scope"
    if re.search(r"bank|konto|account", t):
        return "bank_account"
    # An explicit registration question wins over family/rent words ("with my child, how do I register?").
    if re.search(r"regist|anmeld|ummeld|ikamet", t):
        return "anmeldung"
    # Whole words only: "rent" must not match "different", "current" or "parents".
    if re.search(r"\b(kindergeld|newborns?|twins?|bab(y|ies)|child(ren)?)\b", t):
        return "kindergeld"
    if re.search(r"\b(wohngeld|rent|renting|pension|housing|miete)\b", t):
        return "wohngeld"
    if re.search(r"address|adresse|moved|umzug|wohnungsgeber|taşın", t):
        return "anmeldung"
    return "other"


def _cite(pages: list[Page], marker: str) -> Source | None:
    """Stub citation: prefer a given (live Tavily) page whose URL contains marker, e.g.
    .../120686/de_plain; else the hand-checked page with its own as_of. Never invents a URL."""
    checked = [Page(as_of=stub_data.AS_OF, **p) for p in stub_data.OFFICIAL_PAGES]
    for p in [*pages, *checked]:
        if marker in p.url:
            return _src(p)
    return None


def demo_checklist(pages: list[Page]) -> list[ChecklistItem]:
    """The 4 hand-checked demo items (register, landlord, appointment, bring), each citing a
    real page with that page's own as_of. Used as the stub checklist and to fill gaps in Gemini's."""
    reg = _cite(pages, "/dienstleistung/120686")
    law = _cite(pages, "/bmg/__17")
    appt = _cite(pages, "/terminvereinbarung")
    items = [
        ChecklistItem(id="register", title="Register your new address (Anmeldung)",
                      detail="Required within 14 days of moving in.", due_label="within 14 days",
                      sources=[s for s in (reg, law) if s]),
        ChecklistItem(id="landlord", title="Ask your landlord for the move-in confirmation",
                      detail="The Wohnungsgeberbestätigung is required for the registration.",
                      due_label="now", sources=[s for s in (reg,) if s]),
        ChecklistItem(id="appointment", title="Book a Bürgeramt appointment (or call 115)",
                      detail="Appointments go fast; book as early as possible.", due_label="now",
                      sources=[s for s in (appt,) if s]),
        ChecklistItem(id="bring", title="Bring passport/ID, the form and the landlord confirmation",
                      detail="Every person moving in must be registered.", due_label="on the day",
                      sources=[s for s in (reg,) if s], depends_on=["landlord", "appointment"],
                      documents=["Passport or ID card", "Signed registration form", "Landlord confirmation"],
                      document_notes=["Your valid passport or national ID card; everyone being registered needs one.",
                                      "The registration form (Anmeldung), filled in and signed. BureauCat prepares it.",
                                      "The Wohnungsgeberbestätigung, filled in and signed by your landlord."]),
    ]
    return items


_STOP = {"what", "with", "from", "have", "this", "that", "your", "where", "when", "which", "there", "does",
         "need", "want", "about", "into", "just", "would", "could", "should", "will", "und", "oder", "eine",
         "einen", "der", "die", "das", "mit", "für", "wie"}


def _terms(*texts: str | None) -> set[str]:
    words = re.findall(r"[a-zäöüß]{4,}", " ".join(t for t in texts if t).lower())
    return {w[:7] for w in words if w not in _STOP}    # 7-char stems match German inflections


def relevant_excerpt(content: str, terms: set[str], limit: int = PAGE_CHARS) -> str:
    """The most relevant ~limit characters of a page: sentences ranked by query-term hits, kept in page order."""
    content = re.sub(r"[ \t]+", " ", content or "").strip()
    if len(content) <= limit:
        return content
    chunks = [c.strip() for c in re.split(r"(?<=[.!?:])\s+|\n+", content) if c.strip()]
    ranked = sorted(range(len(chunks)),
                    key=lambda i: (-sum(t in chunks[i].lower() for t in terms), i))
    keep, used = set(), 0
    for i in ranked:
        piece = chunks[i][:limit]
        if used + len(piece) > limit and keep:
            continue
        keep.add(i)
        used += len(piece) + 1
        if used >= limit:
            break
    return " ".join(chunks[i][:limit] for i in sorted(keep))[:limit]


def prompt_pages(pages: list[Page], situation: Situation, question: str | None,
                 limit: int = MAX_PAGES) -> list[Page]:
    """At most limit pages, each trimmed to its most relevant PAGE_CHARS characters (less prompt = faster)."""
    terms = _terms(question, situation.topic, situation.service.replace("_", " "), situation.to_city,
                   " ".join(situation.parts))
    return [p.model_copy(update={"content": relevant_excerpt(p.content, terms)}) for p in pages[:limit]]


class NDJSONParser:
    """Incremental parser for a stream of JSON objects (one per line, but tolerant of pretty-printing,
    code fences and junk between objects). Calls on_obj(dict) as soon as each object is complete."""

    def __init__(self, on_obj: Callable[[dict], None]):
        self.buf = ""
        self.on_obj = on_obj
        self.count = 0
        self._dec = json.JSONDecoder()

    def feed(self, text: str) -> None:
        self.buf += text
        self._drain(final=False)

    def close(self) -> None:
        self._drain(final=True)
        self.buf = ""

    def _drain(self, final: bool) -> None:
        start = 0
        while True:
            start = self.buf.find("{", start)
            if start < 0:
                self.buf = ""
                return
            try:
                obj, end = self._dec.raw_decode(self.buf, start)
            except json.JSONDecodeError:
                if final:               # broken object at the end: skip to the next one
                    start += 1
                    continue
                self.buf = self.buf[start:]   # incomplete: wait for more text
                return
            self.buf = self.buf[end:]
            start = 0
            if isinstance(obj, dict):
                self.count += 1
                self.on_obj(obj)


def _stream_model(key: str, payload: dict, model: str, timeout: float, on_obj: Callable[[dict], None]) -> int:
    """streamGenerateContent (SSE): feed the model's text into an NDJSON parser as it arrives.
    Returns the number of objects parsed. Raises HTTPException(503) on HTTP errors or when over budget."""
    url = f"{API_BASE}/{model}:streamGenerateContent"
    deadline = time.monotonic() + timeout
    parser = NDJSONParser(on_obj)
    try:
        with _client.stream("POST", url, params={"alt": "sse"}, json=_with_thinking(payload, model),
                            headers={"x-goog-api-key": key},
                            timeout=httpx.Timeout(timeout, connect=min(5.0, timeout))) as resp:
            if resp.status_code != 200:
                resp.read()
                raise HTTPException(status_code=503,
                                    detail=f"Gemini API error: {resp.status_code} {resp.text[:500]}")
            for line in resp.iter_lines():
                if time.monotonic() > deadline:
                    raise HTTPException(status_code=503, detail="Gemini stream exceeded its time budget")
                if not line.startswith("data:"):
                    continue
                chunk = json.loads(line[5:])
                if chunk.get("usageMetadata") and (chunk.get("candidates") or [{}])[0].get("finishReason"):
                    record_tokens(model, chunk["usageMetadata"])
                for cand in (chunk.get("candidates") or [])[:1]:
                    for part in (cand.get("content") or {}).get("parts") or []:
                        if not part.get("thought"):
                            parser.feed(part.get("text", ""))
    except httpx.HTTPError as e:
        raise HTTPException(status_code=503, detail=f"Gemini stream failed: {type(e).__name__}") from e
    except json.JSONDecodeError as e:
        raise HTTPException(status_code=503, detail=f"Gemini stream returned invalid JSON: {e}") from e
    parser.close()
    return parser.count


def _to_item(item_data: dict, by_url: dict[str, Source]) -> ChecklistItem | None:
    """Gemini item -> ChecklistItem; None when it cites no given page (no source, no claim) or is malformed."""
    sources = [by_url[u] for u in item_data.get("source_urls") or [] if isinstance(u, str) and u in by_url]
    if not sources or not item_data.get("id") or not item_data.get("title"):
        return None
    docs = _str_list(item_data.get("documents"), 8, 80)
    notes = _str_list(item_data.get("document_notes"), 8, 240)
    return ChecklistItem(id=str(item_data["id"]), title=str(item_data["title"]),
                         detail=str(item_data.get("detail") or ""), due_label=str(item_data.get("due_label") or ""),
                         sources=sources, depends_on=_str_list(item_data.get("depends_on"), 6, 40),
                         # notes are matched by position: a count mismatch means they may be shifted, so drop them
                         documents=docs, document_notes=notes if len(notes) == len(docs) else [])


def _str_list(value, max_items: int, max_len: int) -> list[str]:
    """Model output -> a short list of short, non-empty strings (anything else is dropped)."""
    if not isinstance(value, list):
        return []
    return [str(v).strip()[:max_len] for v in value if isinstance(v, str | int) and str(v).strip()][:max_items]


_CHECKLIST_RULES = (
    "You are BureauCat. Write a personalized checklist for the user based ONLY on the provided pages. "
    "Each checklist item must cite at least one of the provided page URLs in source_urls. "
    "If an item cannot be sourced from the provided pages, omit it. "
    "Do NOT compute the exact 'due' date; only provide a qualitative "
    "'due_label' like 'within 14 days' or 'now'. "
    "Answer EXACTLY the user's question, never a different one. "
    "Give a complete checklist, usually 3 to 6 steps: what to prepare (documents, prerequisites), "
    "the application or appointment itself, and what comes after (deadlines, waiting for the decision), "
    "as far as the pages support it. "
    "List the steps in the exact order the user must do them: every prerequisite comes before the step that "
    "needs it (e.g. get the landlord confirmation BEFORE registering, prepare documents BEFORE applying). "
    "Be specific to the user's city when the pages allow it. Prefer official pages as sources. "
    "Do not claim something is required unless a page says so; say 'usually' or 'often' when pages are vague. "
    "ADDRESS REGISTRATION: follow the 'Registration step' line of the user situation. When it says 'not "
    "needed', write NO step about registering an address. When it says 'needed', include it as an early step "
    "with the exact id 'register', citing a registration (Anmeldung) page; any step for registering the address "
    "MUST use the exact id 'register'. Only add a deadline (like 'within 14 days') to the registration step if "
    "the user explicitly mentions moving or arriving; otherwise give it NO deadline label. "
    "Other items should have short intuitive ids like 'landlord' or 'bring'. "
    "DEPENDENCIES: give every item 'depends_on', the ids of EARLIER items it cannot start without, or [] when it "
    "can start right away. Steps the user can do at the same time must NOT depend on each other (e.g. getting the "
    "landlord confirmation and booking the appointment can run in parallel). "
    "DOCUMENTS: when a step is about getting, preparing or bringing papers, list each paper in 'documents' as a "
    "short name in the answer language; when the paper has an official German name, add it in brackets "
    "(e.g. 'Landlord confirmation (Wohnungsgeberbestätigung)', 'Birth certificate (Geburtsurkunde)'); otherwise []. "
    "For each paper add one entry to 'document_notes', same order: one short sentence in the answer language on "
    "what the paper is and where or from whom the user gets it, only as far as the pages say. "
    "LANGUAGE: write the summary and every title, detail and due_label in the answer language given in the "
    "user situation, never in English unless that is the answer language. Official German terms (Anmeldung, "
    "Ausländerbehörde, Jobcenter) may stay in German, ideally with a short explanation. "
    "PARTS: when the user situation lists parts, cover every part with at least one step, as far as the pages "
    "support it; with three or more parts write 5 to 8 steps (the main parts often need a preparation and an "
    "application step). Name the exact permit or benefit (e.g. 'EU Blue Card', 'Aufenthaltserlaubnis nach § 24', "
    "'Bürgergeld') when the pages do. "
    "LEAVING GERMANY: split it into the steps the pages support: the deregistration form or "
    "appointment at the registration office of the city they live in, the deregistration (Abmeldung) itself with "
    "its time limit, keeping the deregistration certificate (Abmeldebestätigung) as proof, and cancelling the "
    "Rundfunkbeitrag; health insurance, pension or tax office only when a page covers them. "
    "Cover the user's WHOLE goal, not only address registration. Moving from outside the EU/EEA/Switzerland: "
    "include the entry visa (if needed for their nationality) and the residence permit at the "
    "Ausländerbehörde, plus purpose-specific steps the pages support (students: university admission, "
    "blocked account / proof of funds, health insurance; workers: job offer, recognition of qualifications). "
    "Registration is usually just one step of such a plan. "
    "For Kindergeld, warn that the benefit is paid back only 6 months before the application. "
    "For Wohngeld, say she may be eligible, never name an amount. "
    "For Rundfunkbeitrag, explain that it is paid per household. "
    "If a flatmate already pays, you do not need to pay separately. "
    "The summary must fit anyone in the same situation (service, city, number of people): do not repeat "
    "dates, names or the city the user moved from.\n\n"
)

_NDJSON_FORMAT = (
    "OUTPUT FORMAT (strict): NDJSON. One compact JSON object per line, no markdown, no code fences, no array. "
    "First one line per checklist item, in order: "
    '{"id": "...", "title": "...", "detail": "...", "due_label": "...", "source_urls": ["<exact page URL>"], '
    '"depends_on": ["<earlier id>"], "documents": ["<paper>"], "document_notes": ["<what it is, where to get it>"]}. '
    'Then as the LAST line: {"summary": "<short plain-language summary shown above the checklist>"}.\n\n'
)

_CHECKLIST_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "summary": {
            "type": "STRING",
            "description": "Short plain-language summary shown above the checklist"
        },
        "items": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "id": {"type": "STRING", "description": "Short unique ID like 'register' or 'landlord'"},
                    "title": {"type": "STRING"},
                    "detail": {"type": "STRING"},
                    "due_label": {
                        "type": "STRING",
                        "description": "Human label: 'within 14 days', 'now', 'on the day', etc."
                    },
                    "source_urls": {
                        "type": "ARRAY",
                        "items": {"type": "STRING", "description": "The exact URL of the source page"}
                    },
                    "depends_on": {
                        "type": "ARRAY",
                        "items": {"type": "STRING", "description": "id of an EARLIER item this step needs first"}
                    },
                    "documents": {
                        "type": "ARRAY",
                        "items": {"type": "STRING", "description": "one paper to get or bring, short name"}
                    },
                    "document_notes": {
                        "type": "ARRAY",
                        "items": {"type": "STRING", "description": "per paper, same order: what it is, where to get it"}
                    }
                },
                "required": ["id", "title", "detail", "due_label", "source_urls"]
            }
        }
    },
    "required": ["summary", "items"]
}

PARTIAL_SUMMARY = "Here is what to do, with the official source for each step."


def write_checklist(situation: Situation, pages: list[Page], question: str | None = None,
                    timeout: float = 25.0,
                    on_item: Callable[[ChecklistItem], None] | None = None,
                    registration: bool | None = None, leaving: bool = False,
                    max_pages: int = MAX_PAGES, notes: list[str] | None = None,
                    must_include: list[str] | None = None,
                    missing: list[str] | None = None) -> tuple[str, list[ChecklistItem]]:
    """Return (summary, checklist). Each item must cite at least one of the given pages.
    Deadlines are NOT computed here: the agent fills `due` deterministically afterwards.
    With on_item, the checklist is streamed (NDJSON over streamGenerateContent) and on_item(item) is called
    for every sourced item the moment it is complete; without it, one JSON response (unchanged /api/ask path)."""
    key = require("GEMINI_API_KEY", "Gemini", IMPLEMENTED)
    if IMPLEMENTED and key:
        start = time.monotonic()
        pages = prompt_pages(pages, situation, question, limit=max_pages)
        pages_context = [f"URL: {p.url}\nTitle: {p.title}\nAs of: {p.as_of}\nContent:\n{p.content}\n---"
                         for p in pages]
        rules = f"ADDITIONAL RULES FROM AMTSHELFER.MD:\n{_get_amtshelfer_rules()}"
        lang_code = (situation.language or "en").lower()[:2]
        reg_line = {True: "needed (id 'register')", False: "not needed: write no address-registration step",
                    None: "only if the goal needs a registered address"}[registration]
        user_prompt = (
            f"User question: {question or situation.topic or ''}\n"
            f"User situation:\n"
            f"Service: {situation.service}\n"
            f"Goal: {situation.topic or situation.service}\n"
            + (f"Parts: {'; '.join(situation.parts)}\n" if situation.parts else "")
            + f"From: {situation.from_city or situation.from_country}\n"
            f"City: {situation.to_city or 'none (nationwide topic: no city-specific steps)'}\n"
            + ("Leaving Germany: yes\n" if leaving else "")
            + f"Registration step: {reg_line}\n"
            + (f"Steps: write at least {min(8, len(situation.parts) + 1)} steps, at least one per part (split "
               "preparation and application where the pages support it)\n" if len(situation.parts) >= 3 else "")
            + f"People: {situation.people}\n"
            + "".join(f"Note: {n}\n" for n in notes or [])
            + (f"Must cover (name it in a step when the pages support it): "
               f"{'; '.join(k.replace('|', ' or ') for k in must_include)}\n" if must_include else "")
            + (f"IMPORTANT: an earlier answer had no step about {'; '.join(k.replace('|', ' or ') for k in missing)}"
               ". Add it, sourced from the pages.\n" if missing else "")
            + f"Answer language: {i18n.language_name(lang_code)} ({lang_code})\n\n"
            f"Pages:\n"
            f"{''.join(pages_context)}\n"
        )
        by_url = {p.url: _src(p) for p in pages}

        if on_item is not None:
            streamed: list[ChecklistItem] = []
            summary: list[str] = []

            def on_obj(obj: dict) -> None:
                if "summary" in obj and "title" not in obj:
                    summary.append(str(obj["summary"]))
                    return
                item = _to_item(obj, by_url)
                if item is not None:
                    streamed.append(item)
                    on_item(item)

            payload = {
                "contents": [{"parts": [{"text": user_prompt}]}],
                "generationConfig": {"responseMimeType": "text/plain"},
                "systemInstruction": {"parts": [{"text": _CHECKLIST_RULES + _NDJSON_FORMAT + rules}]},
            }
            try:
                _stream_model(key, payload, answer_model(), timeout * 0.6, on_obj)
            except HTTPException as e:
                from app.log import log_structured
                log_structured("warn", 200, f"checklist stream failed after {len(streamed)} items: {e.detail}",
                               "gemini")
            if streamed:
                return (summary[-1] if summary else PARTIAL_SUMMARY), streamed
            # Nothing usable streamed: one non-streaming attempt on the fallback model, then the deterministic list.
            fallback_models: tuple[str, ...] | None = (FALLBACK_MODEL,)
        else:
            fallback_models = None

        payload = {
            "contents": [{"parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "responseMimeType": "application/json",
                "responseSchema": _CHECKLIST_SCHEMA
            },
            "systemInstruction": {"parts": [{"text": _CHECKLIST_RULES + rules}]}
        }
        try:
            data = _call_gemini(key, payload, budget=max(1.0, timeout - (time.monotonic() - start)),
                                models=fallback_models)
        except HTTPException as e:
            from app.log import log_structured
            log_structured("warn", 200, f"fallback to deterministic checklist: {e.detail}", "gemini")
            data = None       # Gemini unavailable: use the deterministic sourced checklist below
        if data is not None:
            checklist = [i for i in (_to_item(d, by_url) for d in data.get("items", [])) if i is not None]
            return data.get("summary", ""), checklist

    to_c = (situation.to_city or "berlin").strip().lower()
    is_berlin = to_c in ("berlin", "berlin.de", "берлін", "берлин", "")
    if situation.service != "anmeldung" or not is_berlin:
        return _generic_checklist(situation, pages)
    items = demo_checklist(pages)
    from_loc = situation.from_city or situation.from_country
    origin = f" from {from_loc}" if from_loc else ""
    summary = (f"You moved{origin} to {situation.to_city or 'Berlin'}. You must register your new address "
               "within 14 days. Here is what to do, with the official source for each step.")
    return summary, items

def _generic_checklist(situation: Situation, pages: list[Page]) -> tuple[str, list[ChecklistItem]]:
    """Deterministic sourced answer for services without a hand-written checklist."""
    to_c = (situation.to_city or "berlin").strip().lower()
    is_berlin = to_c in ("berlin", "berlin.de", "берлін", "берлин", "")
    if is_berlin:
        reg = _cite(pages, "/dienstleistung/120686")
    elif situation.service == "anmeldung":
        anm = [
            p for p in pages
            if any(w in p.url.lower() or w in p.title.lower() for w in ("anmeldung", "wohnsitz", "wohn", "melde"))
        ]
        reg = _src(anm[0]) if anm else (_src(pages[0]) if pages else None)
    else:
        # For other cities, pick the first Anmeldung-related page if available
        anm = [p for p in pages if "anmeldung" in p.url.lower() or "wohnsitz" in p.url.lower()]
        reg = _src(anm[0]) if anm else None
    
    bafin = _cite(pages, "bafin.de") or _cite(pages, "basiskonto")
    items = []
    if reg:
        sources = [reg]
        moved = bool(situation.from_city or situation.from_country or situation.move_in_date)
        if situation.service == "anmeldung":
            title = "Register your new address (Anmeldung)"
            due_label = "within 14 days"
            detail = "You must register your address within 14 days of moving in."
        elif moved:
            title = "Register your main address"
            due_label = "within 14 days"
            if situation.service == "bank_account" and bafin:
                sources.append(bafin)
                detail = ("You must register your address within 14 days of moving in. "
                          "Banks often request a registration certificate (Meldebescheinigung) or proof of address.")
            else:
                detail = ("You must register your address within 14 days of moving in. "
                          "Banks and many offices ask for your registration certificate (Meldebescheinigung).")
        else:
            title = "If your address is not registered yet: register it first"
            due_label = ""
            if situation.service == "bank_account" and bafin:
                sources.append(bafin)
                detail = "Banks often request a registration certificate (Meldebescheinigung) or proof of address."
            else:
                detail = ("Banks and many offices ask for your registration certificate "
                          "(Meldebescheinigung).")
        
        items.append(ChecklistItem(id="register", title=title,
                                   detail=detail,
                                   due_label=due_label, sources=sources))
    used_urls = {reg.url} if reg else set()
    filtered_pages = [p for p in pages if p.url not in used_urls and "/dienstleistung/120686" not in p.url]
    for i, p in enumerate(filtered_pages[:4], 1):
        items.append(ChecklistItem(id=f"step{i}", title=p.title[:90], detail=re.sub(r"\s+", " ", p.content)[:220],
                                   due_label="next", sources=[_src(p)]))
    goal = situation.topic or situation.service.replace("_", " ")
    topic_str = f"{situation.topic or ''} {situation.service or ''}".lower()
    if any(k in topic_str for k in ("rundfunk", "tv tax", "beitrag", "broadcast")):
        return (
            "The Rundfunkbeitrag (broadcast fee) is paid per household (Wohnung), not per person. "
            "If a flatmate in your shared flat (WG) already pays it for the residence, "
            "you do not need to pay separately. "
            f"Here is what official sources say about: {goal}. Each step links to its source."
        ), items
    if situation.service == "anmeldung":
        from_loc = situation.from_city or situation.from_country
        origin = f" from {from_loc}" if from_loc else ""
        return (f"You moved{origin} to {situation.to_city or 'your new city'}. You must register your new address "
                "within 14 days. Here is what to do, with the official source for each step."), items
    return (f"Here is what official sources say about: {goal}. Each step links to its source."), items


def answer_followup(
    situation: Situation, message: str, pages: list[Page], timeout: float = 25.0, context: str | None = None,
    plan: list[str] | None = None, history: list[dict] | None = None,
) -> tuple[str, list[Source]]:
    """Answer a follow-up question based on the official pages."""
    key = require("GEMINI_API_KEY", "Gemini", IMPLEMENTED)
    if IMPLEMENTED and key:
        schema = {
            "type": "OBJECT",
            "properties": {
                "answer": {"type": "STRING"},
                "source_urls": {
                    "type": "ARRAY",
                    "items": {"type": "STRING"}
                }
            },
            "required": ["answer", "source_urls"]
        }
        
        pages_context = []
        for p in pages:
            pages_context.append(f"URL: {p.url}\nTitle: {p.title}\nAs of: {p.as_of}\nContent:\n{p.content}\n---")
            
        system_instruction = (
            "You are BureauCat, a helpful assistant. Answer the user's follow-up question about THEIR goal and plan "
            "(given below). Questions are often short, vague or misspelled (e.g. 'waht is the cost?'): interpret "
            "them in the context of the goal and the plan, never ask what procedure they mean when the goal says it. "
            "Base the answer on the provided pages; if they don't cover it, give the generally known answer for "
            "this procedure, say it is general information and which office confirms it. "
            "Answer in the user's language. Keep it short and concrete (fees in euros, deadlines, documents). "
            "If the user asks about a service and key details are missing from their situation "
            "(e.g., number of children or twins for Kindergeld, rent amount for Wohngeld), "
            "ask them conversationally for this missing information so you can give a precise answer. "
            "Respond naturally and stay in persona. "
            "If the answer is not in the provided pages and you don't need more info, say so. "
            "If providing an answer, include the exact URLs of the source pages used for the answer "
            "in source_urls.\n\n"
            "ADDITIONAL RULES FROM AMTSHELFER.MD:\n"
            f"{_get_amtshelfer_rules()}"
        )
        
        user_prompt = (
            f"User situation:\n"
            f"Goal: {situation.topic or situation.service}\n"
            f"Service: {situation.service}\n"
            f"From: {situation.from_city}\n"
            f"To: {situation.to_city}\n"
            f"People: {situation.people}\n"
            f"Language: {situation.language}\n\n"
        )
        if plan:
            user_prompt += "Their plan (checklist steps):\n" + "".join(f"- {t}\n" for t in plan[:12] if t) + "\n"
        if history:
            turns = [f"{'User' if m.get('role') == 'user' else 'BureauCat'}: {str(m.get('text', ''))[:400]}"
                     for m in history if isinstance(m, dict) and m.get("text")]
            if turns:
                user_prompt += ("Earlier conversation (for references like 'and how much does it cost?'):\n"
                                + "\n".join(turns) + "\n\n")
        if context:
            user_prompt += f"The user is viewing {context} (a hint; the question may be about the whole goal)\n\n"
        user_prompt += (
            f"Question: {message}\n\n"
            f"Pages:\n"
            f"{''.join(pages_context)}\n"
        )
        
        payload = {
            "contents": [{"parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "responseMimeType": "application/json",
                "responseSchema": schema
            },
            "systemInstruction": {
                "parts": [{"text": system_instruction}]
            }
        }
        
        is_simple = len(message) < 150
        city = (situation.to_city or "berlin").strip().lower()
        is_berlin = city in ("berlin", "berlin.de", "берлін", "берлин", "")
        fallback_src = _cite(pages, "/dienstleistung/120686") if is_berlin else (_src(pages[0]) if pages else None)
        try:
            data = _call_gemini(key, payload, budget=15.0 if is_simple else timeout, fast=is_simple)
        except HTTPException as e:
            from app.log import log_structured
            log_structured("warn", 200, f"fallback to stub answer: {e.detail}", "gemini")
            ans = "This is a stub answer to your follow-up question."
            return ans, [fallback_src] if fallback_src else []
        
        by_url = {p.url: _src(p) for p in pages}
        sources = []
        for url in data.get("source_urls", []):
            if url in by_url:
                sources.append(by_url[url])
                
        return data.get("answer", ""), sources

    # Stub mode
    city = (situation.to_city or "berlin").strip().lower()
    is_berlin = city in ("berlin", "berlin.de", "берлін", "берлин", "")
    fallback_src = _cite(pages, "/dienstleistung/120686") if is_berlin else (_src(pages[0]) if pages else None)
    ans = "This is a stub answer to your follow-up question."
    return ans, [fallback_src] if fallback_src else []


def map_fields(message: str, form_id: str) -> dict[str, str]:
    """Map free-text to form fields. Sensitive keys are filtered before calling the LLM."""
    key = require("GEMINI_API_KEY", "Gemini", IMPLEMENTED)
    schema = load_schema(form_id)
    
    # Filter out sensitive and signature fields
    safe_fields = [
        {"key": f.key, "label": f.label, "type": f.type, "options": f.options} 
        for f in schema.fields if not f.sensitive and not f.signature
    ]

    if not IMPLEMENTED or not key:
        return {}

    prompt = (
        f"Map the following message to the provided form fields.\n\nMessage: {message}\n\n"
        f"Form fields: {json.dumps(safe_fields)}\n\n"
        "Return a JSON object with the mapped keys and their values. Dates must be in YYYY-MM-DD. "
        "Omit any keys that cannot be confidently mapped from the message."
    )
    
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
        }
    }
    # Key goes in a header, never the URL: httpx error messages include the URL.
    url = f"{API_BASE}/{answer_model()}:generateContent"

    try:
        resp = _client.post(url, json=_with_thinking(payload, answer_model()), headers={"x-goog-api-key": key},
                            timeout=TIMEOUT_S)
        resp.raise_for_status()
        data = resp.json()
        text = data["candidates"][0]["content"]["parts"][0]["text"]
        result = json.loads(text)
        
        safe_keys = {f["key"] for f in safe_fields}
        return {k: str(v) for k, v in result.items() if k in safe_keys and isinstance(v, (str, int, float, bool))}
    except Exception as e:
        from app.log import log_structured
        status = getattr(getattr(e, "response", None), "status_code", "")
        log_structured("warn", 200, f"fallback: map_fields failed: {type(e).__name__} {status}".strip(), "gemini")
        return {}


CLARIFY_MARKER = "About me:"   # the UI appends the user's answers under this line; then we never ask again
CLARIFY_RULES = (
    "You help newcomers with German bureaucracy. Decide whether the user's question is missing facts that would "
    "CHANGE the official answer (which procedure, office, documents, deadlines or eligibility apply). "
    "Typical examples: "
    "nationality (EU/EEA/Swiss vs. non-EU) for residence, work or benefits; length of stay (under/over 3 months) for "
    "registration; employment status, income, children or marital status for benefits and taxes; the city when the "
    "procedure differs by city and no city is named. Ask 0 to 3 short questions, only the ones that really matter. "
    "Ask NOTHING (empty list) when the message already gives enough, when a general answer works for everyone, "
    "or when the topic is not German bureaucracy. A move between two German cities needs no questions. "
    "Never ask for names, ID or passport numbers, addresses, phone numbers or other identifying data. "
    "Each question gets 2 to 5 short tap-to-answer options (a few words each). "
    "First set message_language to the ISO code of the language the user WROTE in (an English sentence about "
    "Germany is 'en'; the topic being Germany never makes it German). "
    "Write questions and options in this language: {lang}."
)


@functools.lru_cache(maxsize=512)
def clarify(message: str, language: str = "message_language (the language the user wrote in)",
            timeout: float = 8.0) -> tuple:
    """Follow-up questions to ask BEFORE answering, as tuples (id, question, options). Empty when nothing important
    is missing, when Gemini is unavailable or slow (the answer must never wait on this)."""
    if CLARIFY_MARKER in message:
        return ()
    key = require("GEMINI_API_KEY", "Gemini", IMPLEMENTED) if IMPLEMENTED else None
    if not key:
        return ()
    schema = {"type": "OBJECT", "propertyOrdering": ["message_language", "questions"], "properties": {
        "message_language": {"type": "STRING"},
        "questions": {"type": "ARRAY", "items": {
        "type": "OBJECT", "properties": {
            "id": {"type": "STRING", "description": "short snake_case topic, e.g. nationality, length_of_stay"},
            "question": {"type": "STRING"},
            "options": {"type": "ARRAY", "items": {"type": "STRING"}}},
        "required": ["id", "question", "options"]}}}, "required": ["message_language", "questions"]}
    payload = {"contents": [{"parts": [{"text": message}]}],
               "generationConfig": {"responseMimeType": "application/json", "responseSchema": schema},
               "systemInstruction": {"parts": [{"text": CLARIFY_RULES.format(lang=language)}]}}
    try:
        out = _call_gemini(key, payload, budget=timeout, models=(answer_model(), understand_model()))  # lite garbles
    except HTTPException:
        return ()
    qs = []
    for q in (out.get("questions") or [])[:3]:
        text = str(q.get("question") or "").strip()
        opts = tuple(str(o).strip()[:60] for o in (q.get("options") or []) if str(o).strip())[:5]
        if text:
            qs.append((str(q.get("id") or f"q{len(qs) + 1}")[:40], text[:200], opts))
    return tuple(qs)


ACTION_PAGE_CHARS = 12000      # characters per page given to extract_actions (main content first)
_ACTIONS_SCHEMA = {
    "type": "ARRAY",
    "items": {
        "type": "OBJECT",
        "properties": {
            "kind": {"type": "STRING", "enum": ["online_service", "account", "booking", "phone", "address", "hours"]},
            "label": {"type": "STRING", "description": "Short English label, max 8 words"},
            "value": {"type": "STRING", "description": "Copied EXACTLY from the page: full URL, phone, address or "
                                                       "opening hours"},
            "step": {"type": "STRING", "enum": ["register", "form", "appointment", "account"]},
            "page": {"type": "INTEGER", "description": "Number of the page the value was copied from"},
        },
        "required": ["kind", "label", "value", "step", "page"],
    },
}
_ACTIONS_RULES = (
    "You find the places where a person can ACT for one official procedure in one German city: the online "
    "service to apply, the account login it needs (BundID, Servicekonto), the appointment booking page, the "
    "office phone number, the office address and the opening hours. Use ONLY the pages below. Copy every value "
    "EXACTLY as it is written on the page (character for character); a URL must be a link target on that page "
    "(markdown link in parentheses) or a full URL written in the text. Relative links: give them as written. "
    "Only actions for THIS procedure (ignore other procedures on the pages). Never invent, complete or reformat "
    "a value; never guess. Skip general links (home page, contact form, privacy, language versions, PDF forms). "
    "kind: online_service = start the procedure online; account = create or log in to the account the online "
    "service needs; booking = appointment booking page; phone/address/hours = of the office that handles it. "
    "phone: one number per item. address: street, number, postcode and city of the office. hours: only the "
    "regular weekly opening hours, as short as written (e.g. 'Mo-Fr 7-19 Uhr'), no notes or closing days. "
    "step: booking, phone, address, hours -> appointment; online_service -> register; account -> account. "
    "At most 8 items, the most useful first. No relevant action on the pages -> []."
)


def _action_page_text(content: str) -> str:
    i = content.find("\n# ")                    # skip the navigation before the main heading
    body = content[i + 1:] if 0 <= i < len(content) // 2 else content
    return body[:ACTION_PAGE_CHARS]


def extract_actions(city: str, service: str, pages: list[Page], budget: float = 15.0) -> list[dict]:
    """Candidate direct actions from full official pages (Tavily Extract). Returns [{kind, label, value, step,
    source_url}]. Candidates are NOT trusted: app/actions.py verifies every value against the page text.
    Raises HTTPException(503) when Gemini fails; [] without a key."""
    key = require("GEMINI_API_KEY", "Gemini", IMPLEMENTED)
    if not key or not pages:
        return []
    text = "\n\n".join(f"=== PAGE {i + 1}: {p.url}\n{_action_page_text(p.content)}" for i, p in enumerate(pages))
    payload = {
        "contents": [{"parts": [{"text": f"City: {city}\nProcedure: {service}\n\n{text}"}]}],
        "generationConfig": {"responseMimeType": "application/json", "responseSchema": _ACTIONS_SCHEMA,
                             "temperature": 0},
        "systemInstruction": {"parts": [{"text": _ACTIONS_RULES}]},
    }
    data = _call_gemini(key, payload, budget=budget)
    out = []
    for c in data if isinstance(data, list) else []:
        if not isinstance(c, dict):
            continue
        n = c.get("page")
        if isinstance(n, int) and 1 <= n <= len(pages):
            out.append({**{k: c.get(k) for k in ("kind", "label", "value", "step")}, "source_url": pages[n - 1].url})
    return out

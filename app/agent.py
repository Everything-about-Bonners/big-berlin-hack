"""The BureauCat agent: message -> situation -> official sources -> sourced checklist.
Deadlines are computed here in code (never by the LLM) from the move-in date."""

import hashlib
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, timedelta

from app.config import allow_stubs, require
from app.domains import FEDERAL_DOMAINS, official_domains
from app.forms import FORM_FILES
from app.integrations import clickhouse, gemini, tavily
from app.integrations.data_loader import get_city_documents
from app.integrations.gemini import demo_checklist
from app.integrations.tavily import Page
from app.models import AskRequest, AskResponse, ChecklistItem, FollowUpResponse, Situation

REGISTRATION_DAYS = 14  # BMG § 17 (1)
ANMELDUNG_QUERY = "Anmeldung Wohnung {city} Bürgeramt Unterlagen Frist offizielle Seite"
CITY_DOMAINS = {  # official city portals; other cities fall back to federal sources
    "berlin": ["service.berlin.de", "berlin.de"],
    "münchen": ["stadt.muenchen.de", "muenchen.de"],
    "hamburg": ["hamburg.de", "fhh1.hamburg.de"],
    "köln": ["stadt-koeln.de"],
    "frankfurt": ["frankfurt.de"],
    "bonn": ["bonn.de"],
    "dortmund": ["dortmund.de"],
    "karlsruhe": ["karlsruhe.de"],
    "münster": ["stadt-muenster.de"],
    "dresden": ["dresden.de"],
    "bremen": ["buergerservice.bremen.de"],
    "bielefeld": ["bielefeld.de"],
}
CITY_ALIASES = {"munich": "münchen", "muenchen": "münchen", "cologne": "köln", "koeln": "köln",
                "frankfurt am main": "frankfurt", "duesseldorf": "düsseldorf", "dusseldorf": "düsseldorf"}


def city_key(city: str) -> str:
    c = (city or "Berlin").strip().lower()
    return CITY_ALIASES.get(c, c)


def city_domains(city: str) -> list[str]:
    """Return official city and federal domains to restrict search to official sources only."""
    allowed = CITY_DOMAINS.get(city_key(city), []) + FEDERAL_DOMAINS
    return [d for d in allowed if d in official_domains()]


def city_name(city: str) -> str:
    """German spelling for search queries (Munich -> München)."""
    k = city_key(city)
    return k.title() if k in CITY_DOMAINS else (city or "Berlin")
SERVICE_QUERIES = {
    "bank_account": "Bankkonto eröffnen als Neuzuwanderer Basiskonto Voraussetzungen Unterlagen",
    "kindergeld": "Kindergeld beantragen Neugeborene Geburt Familienkasse Voraussetzungen",
    "wohngeld": "Wohngeld beantragen Mietzuschuss Voraussetzungen Unterlagen"
}
FORM_ID = "berlin-anmeldung"
OUT_OF_SCOPE = ("I can help with many different things related to German bureaucracy (allowed bureaucratic topics "
                "include Anmeldung, taxes, child benefit, residence permits, housing benefit, etc.), "
                "but I don't answer random questions. "
                "Try for example: “I moved from Bonn to Berlin. How do I register?”")


def dedupe_sources(items: list[ChecklistItem]) -> list[ChecklistItem]:
    for item in items:
        seen = set()
        unique_sources = []
        for src in item.sources:
            url = src.url
            if "service.berlin.de" in url:
                url = re.sub(r'/standort/\d+', '', url.replace('/de_plain', '')).rstrip('/')
            
            if url not in seen:
                seen.add(url)
                src.url = url
                unique_sources.append(src)
        item.sources = unique_sources
    return items


def apply_deadlines(items: list[ChecklistItem], situation: Situation, today: date) -> list[ChecklistItem]:
    if situation.service == "anmeldung":
        try:
            moved = date.fromisoformat(situation.move_in_date) if situation.move_in_date else today
        except ValueError:
            moved = today
        deadline = moved + timedelta(days=REGISTRATION_DAYS)
        for item in items:
            if item.id in ("register", "landlord"):
                item.due = deadline.isoformat()
                item.due_label = f"by {deadline.day} {deadline:%b}"
    
    return items


DEMO_IDS = ("register", "appointment", "bring", "landlord")
# Words that mark a non-demo Gemini item as a repeat of the appointment / bring step,
# e.g. id "prepare": "Prepare your documents and book an appointment".
_OVERLAP_IDS = {"prepare", "documents", "docs", "book", "booking", "termin", "id", "passport"}
_OVERLAP_WORDS = ("appointment", "termin", "document", "passport", "id card", "unterlagen")


def _overlaps_demo(item: ChecklistItem) -> bool:
    if item.id in _OVERLAP_IDS:
        return True
    text = f"{item.id} {item.title} {item.detail}".lower()
    return any(w in text for w in _OVERLAP_WORDS)


def ensure_demo_items(items: list[ChecklistItem], situation: Situation,
                      pages: list[Page]) -> list[ChecklistItem]:
    """Guarantee the 4 demo items for an Anmeldung, using the hand-checked items from
    gemini.demo_checklist (real pages, their own as_of). Gemini's items win when present."""
    if situation.service != "anmeldung":
        return items
    checked = {i.id: i for i in demo_checklist(pages)}
    by_id = {i.id: i for i in items}

    bring = by_id.get("bring")
    if bring is not None:
        text = f"{bring.title} {bring.detail}".lower()
        if "passport" not in text and "id card" not in text and "ausweis" not in text:
            items = [checked["bring"] if i is bring else i for i in items]
            by_id["bring"] = checked["bring"]

    added = [checked[i] for i in DEMO_IDS if i not in by_id]
    if any(i.id in ("appointment", "bring") for i in added):
        # The hand-checked step now covers it: drop Gemini's overlapping extra item.
        items = [i for i in items if i.id in DEMO_IDS or not _overlaps_demo(i)]
    return items + added


def integration_modes() -> dict[str, str]:
    return {"gemini": gemini.mode(), "tavily": tavily.mode(), "clickhouse": clickhouse.mode()}


def determine_form_id(city: str, service: str, topic: str | None = None, message: str = "") -> str:
    city_lower = city.lower()
    service_lower = service.lower()
    
    form_id_candidate = f"{city_lower}-{service_lower}"
    if form_id_candidate in FORM_FILES:
        return form_id_candidate
        
    if service_lower in FORM_FILES:
        return service_lower

    if service_lower == "kindergeld":
        return "kg1"

    if service_lower == "other":
        text = f"{topic or ''} {message}".lower()
        if "kindergeld" in text or "kg1" in text:
            return "kg1"
        if "wohngeld" in text:
            return "wohngeld"
        
    return "not-supported"


@dataclass
class _CacheEntry:
    situation: Situation
    summary: str
    items: list[ChecklistItem]
    form_id: str
    created_at: float


# Dynamic cache for repeated simple questions, keyed by query hash with TTL.
# Live results only; stubs and fallback responses are never cached.
_cache: dict[str, _CacheEntry] = {}
CACHE_TTL_S = float(os.environ.get("AGENT_CACHE_TTL_S", "86400"))  # 24 hours


def clear_cache() -> None:
    """Clear the in-memory cache (used in tests)."""
    _cache.clear()


def is_cache_enabled() -> bool:
    return os.environ.get("AGENT_CACHE_ENABLED", "1") != "0"


SIMPLE_QUESTION_PATTERNS = [
    re.compile(r"how (do|can) i register", re.IGNORECASE),
    re.compile(r"i moved (from .+) to", re.IGNORECASE),
    re.compile(r"i moved to", re.IGNORECASE),
    re.compile(r"anmeldung", re.IGNORECASE),
    re.compile(r"kindergeld", re.IGNORECASE),
    re.compile(r"wohngeld", re.IGNORECASE),
    re.compile(r"bank account|bankkonto", re.IGNORECASE),
]


def is_simple_question(message: str) -> bool:
    """Identify frequent simple questions (e.g. standard Anmeldung queries)."""
    msg = message.strip()
    if not msg or len(msg) > 200:
        return False
    return any(p.search(msg) for p in SIMPLE_QUESTION_PATTERNS)


def _cache_key(message: str) -> str:
    """Deterministic hash for normalized simple query string."""
    normalized = re.sub(r"[^\w\s]", "", message.strip().lower())
    normalized = re.sub(r"\s+", " ", normalized)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def ask(req: AskRequest, today: date | None = None, progress=None) -> AskResponse:
    """progress(kind, text) is called with live steps (understand/search/found/write/done) for the streaming UI."""
    step = progress or (lambda kind, text: None)
    start_time = time.monotonic()
    budget_s = float(os.environ.get("ASK_BUDGET_S", "60"))  # Gemini needs ~10-20 s for the checklist
    
    def rem() -> float:
        return max(1.0, budget_s - (time.monotonic() - start_time))

    today = today or date.today()

    if is_cache_enabled() and is_simple_question(req.message):
        key = _cache_key(req.message)
        entry = _cache.get(key)
        if entry and (time.monotonic() - entry.created_at < CACHE_TTL_S):
            if not allow_stubs():
                require("GEMINI_API_KEY", "Gemini", gemini.IMPLEMENTED)
                require("TAVILY_API_KEY", "Tavily", tavily.IMPLEMENTED)

            cached_situation = entry.situation.model_copy(deep=True)
            if req.move_in_date:
                cached_situation.move_in_date = req.move_in_date
            cached_items = [i.model_copy(deep=True) for i in entry.items]
            cached_items = apply_deadlines(cached_items, cached_situation, today)
            step("done", f"Done: {len(cached_items)} steps, every one linked to its source")
            case_id = clickhouse.create_case({
                "situation": cached_situation.model_dump(),
                "checklist": [i.model_dump() for i in cached_items],
                "form_id": entry.form_id,
            })
            return AskResponse(
                case_id=case_id,
                situation=cached_situation,
                answer=entry.summary,
                checklist=cached_items,
                form_id=entry.form_id,
                mode={"gemini": "cached", "tavily": "cached", "clickhouse": clickhouse.mode()},
            )

    step("understand", "Understanding your question…")
    situation = gemini.understand(req.message, timeout=rem())
    step("understood", f"Topic: {(situation.topic or situation.service).replace('_', ' ')}"
                       + (f" · {situation.from_city} → {situation.to_city}" if situation.from_city else
                          (f" · {situation.to_city}" if situation.to_city else "")))
    if situation.service == "out_of_scope":      # no search, no checklist, no case
        return AskResponse(case_id="", situation=situation, answer=OUT_OF_SCOPE, checklist=[], form_id="",
                           mode=integration_modes())
    if req.move_in_date:
        situation.move_in_date = req.move_in_date
    city = situation.to_city or "Berlin"
    
    form_id = determine_form_id(city, situation.service, situation.topic, req.message)
    
    pages = get_city_documents(city, situation.service)
    if not pages:
        domains = city_domains(city)
        reg_query = ANMELDUNG_QUERY.format(city=city_name(city))
        topic = situation.topic or req.message
        query = SERVICE_QUERIES.get(situation.service) or f"{topic} {city_name(city)} Unterlagen Frist"
        queries = [reg_query] if situation.service == "anmeldung" else [query, reg_query]
        for q in queries:
            step("search", f"Searching official sources: “{q}”")
        with ThreadPoolExecutor(max_workers=2) as pool:   # both searches at once
            results = list(pool.map(lambda q: tavily.search_official(q, domains=domains), queries))
        registration = results[-1]
        topic_pages = results[0]
        found = {p.url.split("/")[2].removeprefix("www.") for r in results for p in r}
        step("found", f"Found {sum(len(r) for r in results)} pages on {', '.join(sorted(found)[:5])}")
        if situation.service == "anmeldung":
            pages = registration
        else:
            seen, pages = set(), []
            for p in topic_pages + registration[:2]:
                if p.url not in seen:
                    seen.add(p.url)
                    pages.append(p)
    elif situation.service != "anmeldung":
        # If we got local docs for non-anmeldung, also append local anmeldung docs as prerequisite
        reg_pages = get_city_documents(city, "anmeldung")
        if not reg_pages:
            domains = city_domains(city)
            reg_pages = tavily.search_official(ANMELDUNG_QUERY.format(city=city_name(city)), domains=domains)
        seen, combined = set(), []
        for p in pages + reg_pages[:2]:
            if p.url not in seen:
                seen.add(p.url)
                combined.append(p)
        pages = combined

    step("write", "Reading the pages and writing your checklist…")
    summary, items = gemini.write_checklist(situation, pages, question=req.message, timeout=rem())
    
    if form_id == "not-supported" and situation.service == "anmeldung" and city.lower() != "berlin":
        summary += f"\n\nNote: Only the Berlin form is supported yet. Please follow the sourced steps for {city}."
    items = [i for i in items if i.sources]  # no source, no claim
    items = ensure_demo_items(items, situation, pages)
    items = dedupe_sources(items)

    is_fallback = (
        "Here is what to do, with the official source for each step." in summary
        or summary.startswith("Here is what official sources say about:")
    )
    if (
        is_cache_enabled()
        and is_simple_question(req.message)
        and situation.service != "out_of_scope"
        and gemini.mode() == "live"
        and tavily.mode().startswith("live")
        and not is_fallback
    ):
        cache_situation = situation.model_copy(deep=True)
        if req.move_in_date:
            cache_situation.move_in_date = None
        key = _cache_key(req.message)
        _cache[key] = _CacheEntry(
            situation=cache_situation,
            summary=summary,
            items=[i.model_copy(deep=True) for i in items],
            form_id=form_id,
            created_at=time.monotonic(),
        )

    items = apply_deadlines(items, situation, today)
    step("done", f"Done: {len(items)} steps, every one linked to its source")
    case_id = clickhouse.create_case({"situation": situation.model_dump(),
                                      "checklist": [i.model_dump() for i in items], "form_id": form_id})
    return AskResponse(case_id=case_id, situation=situation, answer=summary, checklist=items,
                       form_id=form_id, mode=integration_modes())


def handle_followup(case: dict, message: str) -> FollowUpResponse:
    """Answer a follow-up question for an existing case, citing official pages in the answer.
    new_checklist_items stays empty for now (contract allows an empty list)."""
    situation = Situation(**case["situation"])
    city = situation.to_city or "Berlin"
    query = f"{message} {city} {situation.service}"
    pages = tavily.search_official(query, domains=city_domains(city))
    answer, sources = gemini.answer_followup(situation, message, pages)
    if sources:
        cited = "\n".join(f"- {s.title}: {s.url} (as of {s.as_of})" for s in sources)
        answer = f"{answer}\n\nSources:\n{cited}"
    return FollowUpResponse(answer=answer, new_checklist_items=[])

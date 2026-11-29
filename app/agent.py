"""The BureauCat agent: message -> situation -> official sources -> sourced checklist.
Deadlines are computed here in code (never by the LLM) from the move-in date."""

import contextvars
import hashlib
import html
import logging
import os
import re
import time
import uuid
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, timedelta
from itertools import zip_longest
from typing import Any

from app import (
    case_types,
    citydomains,
    forms,
    i18n,
    live_config,
    metrics,
    plan_rules,
    postcheck,
    providers,
    safety,
    singleflight,
    store,
    timeline,
)
from app.config import allow_stubs, require
from app.domains import FEDERAL_DOMAINS, is_official, official_domains
from app.forms import FORM_FILES
from app.forms import preview as fp
from app.integrations import clickhouse, gemini, tavily
from app.integrations.data_loader import get_city_documents
from app.integrations.gemini import classify, demo_checklist
from app.integrations.tavily import Page
from app.models import AskRequest, AskResponse, ChecklistItem, FollowUpResponse, SearchTransparency, Situation, Source

log = logging.getLogger(__name__)
ANMELDUNG_QUERY = case_types.ANMELDUNG_QUERY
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
CITY_ALIASES = {
    "munich": "münchen", "muenchen": "münchen",
    "мюнхен": "münchen", "мюнхена": "münchen", "мюнхені": "münchen",
    "cologne": "köln", "koeln": "köln",
    "кельн": "köln", "кельна": "köln", "кельні": "köln", "кёльн": "köln", "кёльна": "köln", "кёльне": "köln",
    "frankfurt am main": "frankfurt",
    "duesseldorf": "düsseldorf", "dusseldorf": "düsseldorf",
    "дюссельдорф": "düsseldorf", "дюссельдорфа": "düsseldorf",
    "hamburg": "hamburg", "гамбург": "hamburg", "гамбурга": "hamburg",
    "берлін": "berlin", "берліна": "berlin", "берліні": "berlin",
    "берлин": "berlin", "берлина": "berlin", "берлине": "berlin",
    "leipzig": "leipzig",
    "лейпциг": "leipzig", "лейпцига": "leipzig", "лейпциге": "leipzig",
}


ABOUT_ME = "About me:"   # the UI appends follow-up answers under this line (same as gemini.CLARIFY_MARKER)

def city_key(city: str) -> str:
    c = (city or "Berlin").strip().lower()
    return CITY_ALIASES.get(c, c)


def local_domains(city: str | None) -> list[str]:
    """Official domains of the city: the hand-checked list, else the automatically discovered city site."""
    if not city:
        return []
    return CITY_DOMAINS.get(city_key(city)) or citydomains.discover(city)


def city_domains(city: str | None) -> list[str]:
    """Return official city and federal domains to restrict search to official sources only.
    city None/empty (a nationwide topic): federal domains only."""
    allowed = local_domains(city) + FEDERAL_DOMAINS if city else list(FEDERAL_DOMAINS)
    off = set(official_domains())
    return [d for d in allowed if d in off]


def city_name(city: str) -> str:
    """German spelling for search queries (Munich -> München)."""
    k = city_key(city)
    return k.title() if k in CITY_DOMAINS else (city or "Berlin")
SERVICE_QUERIES = {
    "bank_account": "Bankkonto eröffnen als Neuzuwanderer Basiskonto Voraussetzungen Unterlagen {city}",
    "kindergeld": "Kindergeld beantragen Neugeborene Geburt Familienkasse Voraussetzungen {city}",
    "wohngeld": "Wohngeld beantragen Mietzuschuss Voraussetzungen Unterlagen {city}"
}
FORM_ID = "berlin-anmeldung"
OUT_OF_SCOPE = ("I can help with many different things related to German bureaucracy (allowed bureaucratic topics "
                "include Anmeldung, taxes, child benefit, residence permits, housing benefit, etc.), "
                "but I don't answer random questions. "
                "Try for example: “I moved from Bonn to Berlin. How do I register?”")


def normalise_url(url: str) -> str:
    if "service.berlin.de" in url:
        url = url.replace('/de_plain', '').rstrip('/')
        url = re.sub(r'(?:/(?:standort/\d+|en|uk|tr|ru))+$', '', url)
        if not url.endswith('/'):
            url += '/'
    return url


def dedupe_sources(items: list[ChecklistItem]) -> list[ChecklistItem]:
    for item in items:
        seen = set()
        unique_sources = []
        for src in item.sources:
            url = normalise_url(src.url)

            if url not in seen:
                seen.add(url)
                src.url = url
                unique_sources.append(src)
        item.sources = unique_sources
    return items


def is_application_step(item: ChecklistItem) -> bool:
    text = f"{item.id} {item.title}".lower()
    if any(w in text for w in ("birth", "geburt", "tax", "steuer", "passport", "ausweis", "certificate", "urkunde")):
        return False
    return any(w in text for w in ("apply", "submit", "application", "antrag", "beantragen", "заяв", "طلب",
                                   "başvur", "solicit", "demande"))


def apply_deadlines(items: list[ChecklistItem], situation: Situation, today: date) -> list[ChecklistItem]:
    service = situation.service.lower()
    if service == "other" and situation.topic:
        topic = situation.topic.lower()
        if "elterngeld" in topic:
            service = "elterngeld"
        elif "kinderzuschlag" in topic or "kiz" in topic:
            service = "kinderzuschlag"
        elif "kindergeld" in topic:
            service = "kindergeld"
        elif "wohngeld" in topic:
            service = "wohngeld"

    lang = situation.language
    if service == "anmeldung":
        try:
            moved = date.fromisoformat(situation.move_in_date) if situation.move_in_date else today
        except ValueError:
            moved = today
        deadline = moved + timedelta(days=timeline.REGISTRATION_DAYS)
        for item in items:
            if item.id in ("register", "landlord"):
                item.due = deadline.isoformat()
                item.due_label = i18n.by_date(deadline, lang)
    else:
        rule = {"wohngeld": ("this_month", "wohngeld_note"), "kindergeld": ("within_6_months", "kindergeld_note"),
                "elterngeld": ("within_3_months", "elterngeld_note"),
                "kinderzuschlag": ("this_month", "kinderzuschlag_note")}.get(service)
        if rule:
            for item in items:
                if is_application_step(item):
                    item.due_label = i18n.t(rule[0], lang)
                    item.detail = f"{i18n.t(rule[1], lang)} {item.detail}".strip()
    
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


def link_steps(items: list[ChecklistItem]) -> list[ChecklistItem]:
    """Keep depends_on pointing only at EARLIER items in the final list (no forward refs, no cycles), unique."""
    seen: set[str] = set()
    out = []
    for i in items:
        deps = list(dict.fromkeys(d for d in i.depends_on if d in seen))
        out.append(i if deps == i.depends_on else i.model_copy(update={"depends_on": deps}))
        seen.add(i.id)
    return out


def ensure_demo_items(items: list[ChecklistItem], situation: Situation,
                      pages: list[Page]) -> list[ChecklistItem]:
    """Guarantee the 4 demo items for an Anmeldung, using the hand-checked items from
    gemini.demo_checklist (real pages, their own as_of). Gemini's items win when present."""
    if situation.service != "anmeldung" or city_key(situation.to_city or "berlin") != "berlin":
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


def determine_form_id(city: str, service: str, topic: str | None = None, message: str = "",
                      case_type: str | None = None) -> str:
    """Official library form for the city (forms.determine_form_id), else a federal demo form, else not-supported.
    A case type with its own form list (admin dashboard) limits the choice to those forms: the automatic choice
    when it is in the list (so city-specific Anmeldung forms still win), else the first listed form valid here."""
    service_lower = service.lower()
    official = forms.determine_form_id(city, service_lower, f"{topic or ''} {message}")
    t = live_config.case_type(case_type)
    if t is not None and t["form_ids"] is not None:
        if official in t["form_ids"]:
            return official
        return next((f for f in t["form_ids"] if form_valid_in(f, city)), "not-supported")
    if official:
        return official

    if service_lower in FORM_FILES and service_lower != "not-supported":
        return service_lower

    return "not-supported"


def form_valid_in(form_id: str, city: str | None) -> bool:
    """A library form is valid for this city: federal forms everywhere, Land forms in their Land, city forms in
    their city."""
    from app.forms import filler
    from app.forms.laender import land_of
    lf = filler.library().get(form_id)
    if lf is None:
        return False
    scope = lf.meta.get("scope")
    if scope == "federal":
        return True
    if scope == "land":
        return bool(city) and land_of(city) == lf.meta.get("land_key")
    return bool(city) and forms.city_key(city) == lf.meta.get("city_key")


@dataclass
class _CacheEntry:
    situation: Situation
    summary: str
    items: list[ChecklistItem]
    form_id: str
    created_at: float
    search_transparency: list[SearchTransparency] | None = None


# Answer caches (live results only; stubs and fallback responses are never cached):
# 1. exact message (normalised) -> answer, checked BEFORE understand (no Gemini call at all), CACHE_TTL_S;
# 2. situation (service, city, origin type, people, language[, topic]) -> answer, checked right AFTER
#    understand, so a differently worded question about the same situation skips search + checklist, SITUATION_TTL_S.
# Each worker keeps an in-memory copy; the shared SQLite store (app/store.py) makes hits work across workers.
_cache: dict[str, _CacheEntry] = {}
CACHE_TTL_S = float(os.environ.get("AGENT_CACHE_TTL_S", "86400"))  # 24 hours
SITUATION_TTL_S = float(os.environ.get("AGENT_SITUATION_CACHE_TTL_S", str(6 * 3600)))  # 6 hours
MAX_CACHED_MESSAGE = 500
MAP_FIELDS_TTL_S = 3600.0
# Identical questions asked at the same moment wait this long for the first one's answer (single-flight).
COALESCE_WAIT_S = float(os.environ.get("AGENT_COALESCE_WAIT_S", "40"))


def answer_ttl() -> float:
    """Exact-message answer cache TTL: the admin's live setting, else AGENT_CACHE_TTL_S."""
    return live_config.answer_cache_ttl_s(CACHE_TTL_S)


def clear_cache() -> None:
    """Clear the in-memory and shared answer caches (used in tests)."""
    _cache.clear()
    if _shared_cache():
        store.clear("answer:")


def is_cache_enabled() -> bool:
    return os.environ.get("AGENT_CACHE_ENABLED", "1") != "0"


def _shared_cache() -> bool:
    return os.environ.get("AGENT_SHARED_CACHE", "1") != "0"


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


# Bump when the answer's shape changes (e.g. new item fields), so cached answers in the old shape stop being served.
ANSWER_FORMAT = "4"   # 3: + document_notes, translated paper names; 4: fix move_in_date year


def _cache_key(message: str) -> str:
    """Deterministic hash for normalized simple query string."""
    normalized = re.sub(r"[^\w\s]", "", message.strip().lower())
    normalized = re.sub(r"\s+", " ", normalized)
    return hashlib.sha256(f"{ANSWER_FORMAT}|{normalized}{types_fingerprint()}".encode("utf-8")).hexdigest()


_fp_cache: dict = {"src": None, "fp": ""}


def types_fingerprint() -> str:
    """'' while the case types are the built-in defaults (old cache keys stay valid), else a hash of the
    configuration, so an admin change to the case types is not answered from an older cached answer."""
    types = live_config.case_types()
    if _fp_cache["src"] is not types:
        default = [t["id"] for t in types] == list(case_types.DEFAULT_IDS) and all(map(case_types.is_default, types))
        _fp_cache.update(src=types, fp="" if default else "|ct:" + case_types.fingerprint(types))
    return _fp_cache["fp"]


def case_type_of(situation: Situation) -> dict | None:
    """The situation's enabled case type (app/case_types.py), or None."""
    return live_config.case_type(situation.case_type)


EU_COUNTRIES = {
    "austria", "belgium", "bulgaria", "croatia", "cyprus", "czechia", "czech republic", "denmark", "estonia",
    "finland", "france", "greece", "hungary", "ireland", "italy", "latvia", "lithuania", "luxembourg", "malta",
    "netherlands", "poland", "portugal", "romania", "slovakia", "slovenia", "spain", "sweden",
    # EEA + Switzerland: same freedom of movement for registration purposes
    "iceland", "liechtenstein", "norway", "switzerland",
    "österreich", "belgien", "frankreich", "italien", "niederlande", "polen", "spanien", "schweden", "schweiz",
}
GERMANY = {"germany", "deutschland", "de", "brd"}


def origin_type(situation: Situation) -> str:
    """'de' (moved within Germany / unknown origin), 'eu' (EU/EEA/CH) or 'non_eu'."""
    country = (situation.from_country or "").strip().lower()
    if country:
        if country in GERMANY:
            return "de"
        return "eu" if country in EU_COUNTRIES else "non_eu"
    origin = (situation.from_city or "").strip().lower()
    if origin in EU_COUNTRIES:
        return "eu"
    return "de"   # a bare city with no country: understand() infers from_country for foreign cities


def situation_key(situation: Situation) -> str | None:
    """Cache key for 'the same situation'. Topic is part of it for 'other' (free-form goals) and multi-part goals."""
    if situation.service == "out_of_scope":
        return None
    parts = [ANSWER_FORMAT, situation.service, city_key(situation.to_city) if situation.to_city else "-",
             origin_type(situation), str(situation.people or 1), (situation.language or "en").lower()[:2]]
    if situation.service == "other" or len(situation.parts) > 1:
        parts.append(re.sub(r"\W+", " ", (situation.topic or "").lower()).strip())
    if len(situation.parts) > 1:
        parts.append(";".join(sorted(re.sub(r"\W+", " ", p.lower()).strip() for p in situation.parts)))
    if situation.needs_registration is not None:
        parts.append(f"reg={situation.needs_registration}")
    t = case_type_of(situation)
    if t and (t["id"] not in case_types.LEGACY or not case_types.is_default(t)):
        parts.append(f"ct={t['id']}:{case_types.fingerprint(t)}")   # legacy defaults keep their old keys
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()


LEAVING = re.compile(r"abmeld|deregist|de-regist|leav(e|ing) germany|mov(e|ing) abroad|wegzug|auswander|"
                     r"emigrat|leaving for good|deutschland verlassen|ins ausland", re.IGNORECASE)


def is_leaving(situation: Situation, message: str = "") -> bool:
    """Leaving Germany / deregistering (the user's current city is the one that matters)."""
    return bool(LEAVING.search(f"{situation.topic or ''} {' '.join(situation.parts)} {message}"))


_GARBLED = {"(a)": "ä", "(o)": "ö", "(u)": "ü", "(e)": "ä", "(A)": "Ä", "(O)": "Ö", "(U)": "Ü"}


def _unglitch(text: str) -> str:
    text = html.unescape(text)
    for a, b in _GARBLED.items():
        text = text.replace(a, b)
    return re.sub(r"\s+", " ", re.sub(r"&\s?(?=\d)", "§ ", text)).strip()


def clean_queries(situation: Situation) -> None:
    """The lite model sometimes writes 'Ausl(a)nderbeh(o)rde', 'Ausl&auml;nder' or '&24': restore umlauts and §."""
    situation.search_queries = [q for q in map(_unglitch, situation.search_queries) if q]
    situation.parts = [p for p in map(_unglitch, situation.parts) if p]


# Topics with nationwide rules (no city default) and single procedures that never need a registered address
# first; understand decides, these keep a wobbly answer from adding "I assumed Berlin" or a registration step.
NATIONWIDE = re.compile(r"citizenship|einbürgerung|naturali[sz]|health insurance|krankenvers|krankenkasse|"
                        r"rundfunk|beitragsservice|broadcast|tax id|steuer-?id|steueridentifikation|"
                        r"elterngeld rules|visa requirements", re.IGNORECASE)
LOCAL = re.compile(r"anmeld|address registration|register (an |your )?address|ausländerbehörde|residence permit|"
                   r"aufenthalt|führerschein|driving|gewerbe|trade licen|standesamt|marri|jobcenter|bürgeramt",
                   re.IGNORECASE)
NO_REGISTRATION = re.compile(r"health insurance|krankenvers|krankenkasse|rundfunk|beitragsservice|broadcast|"
                             r"marri|heirat|eheschlie|wedding|elterngeld|parental allowance|citizenship|"
                             r"einbürgerung|naturali[sz]|driving|führerschein|gewerbe|trade licen|business "
                             r"registration", re.IGNORECASE)


def _goal(situation: Situation) -> str:
    return f"{situation.topic or ''} {' '.join(situation.parts)}"


def resolve_city(situation: Situation, message: str = "", guessed_city: str | None = None) -> None:
    """City for the answer: to_city, else current_city, else a German from_city; the current city when leaving.
    No city named: Berlin (assumed, said in the answer) when the procedure is local, else none (nationwide)."""
    origin_de = origin_type(situation) == "de" and not situation.from_country
    named = situation.to_city or situation.current_city or (situation.from_city if origin_de else None)
    if is_leaving(situation, message) and situation.current_city:
        named = situation.current_city
    if not named and guessed_city and city_key(guessed_city) != "berlin":
        named = guessed_city   # the message names a known city that understand missed
    t = case_type_of(situation)
    if t and t["needs_city"] is not True and t["needs_city"] is not False:
        t = None
    if t:
        situation.needs_city = t["needs_city"]          # the case type decides; the guard below still applies
    if NATIONWIDE.search(_goal(situation)) and not LOCAL.search(_goal(situation)):
        situation.needs_city = False
    if named:
        situation.to_city = named
    elif situation.needs_city:
        situation.to_city = "Berlin"
        situation.city_assumed = True
    else:
        situation.to_city = None


def registration_needed(situation: Situation, leaving: bool) -> bool:
    if leaving:
        return False
    if situation.service in ("anmeldung", "bank_account"):
        return True
    moving = bool(situation.from_city or situation.from_country or situation.move_in_date)
    goal = _goal(situation)
    if re.search(r"address registration|\banmeldung\b|register (an |your )?address", goal, re.I):
        return True
    if not moving and NO_REGISTRATION.search(goal):
        return False
    t = case_type_of(situation)
    if t and isinstance(t["needs_registration"], bool):
        return t["needs_registration"]
    if situation.needs_registration is not None:
        return situation.needs_registration
    return bool(situation.from_city or situation.from_country or situation.move_in_date) \
        or situation.service in ("kindergeld", "wohngeld")


_REG_PAGE = re.compile(r"anmeld|wohnsitz|meldebe|melderecht|meldewesen|ummeld|wohnungsgeber|/120686|/bmg/|"
                       r"address registration|register(ing)? (your|an|the) address", re.IGNORECASE)
_REG_TITLE = re.compile(r"(regist|anmeld|ummeld).{0,40}(address|adresse|wohnsitz|wohnung|residence|flat|apartment)|"
                        r"(address|adresse|wohnsitz|residence).{0,20}(regist|anmeld)|^anmeldung\b", re.IGNORECASE)


def is_registration_page(url: str, title: str = "") -> bool:
    t = f"{url} {title}"
    return bool(_REG_PAGE.search(t)) and not re.search(r"gewerbe|rundfunk|beitrag|kfz|fahrzeug", t, re.I)


def is_register_item(item: ChecklistItem) -> bool:
    if item.id == "register":
        return True
    return bool(_REG_TITLE.search(item.title)) and not re.search(r"rundfunk|beitrag|broadcast|gewerbe|business|"
                                                                 r"trade|vehicle|\bcar\b|kfz|deregist|de-regist|"
                                                                 r"abmeld|unregist", item.title, re.I)


def gate_registration(items: list[ChecklistItem], situation: Situation, needed: bool,
                      reg_pages: list[Page]) -> list[ChecklistItem]:
    """No registration step unless the goal needs it; a registration step must cite a registration page."""
    if not needed:
        return [i for i in items if not is_register_item(i)]
    moved = situation.service == "anmeldung" or bool(situation.from_city or situation.from_country
                                                     or situation.move_in_date)
    out = []
    for item in items:
        if is_register_item(item):
            item = item.model_copy(deep=True)
            if not any(is_registration_page(s.url, s.title) for s in item.sources):
                item.sources = [_src(p) for p in reg_pages if is_registration_page(p.url, p.title)][:1]
            if not item.sources:
                continue
            if item.id == "register" and not moved and situation.service != "anmeldung":
                item.title, item.due_label = i18n.t("register_first", situation.language), ""
        out.append(item)
    return out


def _src(p: Page) -> Source:
    return Source(title=p.title, url=p.url, as_of=p.as_of, official=is_official(p.url))


PORTAL = Source(title="Verwaltungsportal des Bundes (Behördenfinder)", url="https://verwaltung.bund.de/portal/DE",
                as_of="2026-11-28")


def where_to_ask(situation: Situation, pages: list[Page]) -> ChecklistItem:
    """Last resort for an in-scope question with no sourced step: where to ask, citing the best page we have."""
    own = [p for p in pages if any(p.url.split("/")[2].removeprefix("www.").endswith(d)
                                   for d in local_domains(situation.to_city))]
    best = (own or [p for p in pages if is_official(p.url)] or pages)
    src = _src(best[0]) if best else PORTAL
    return ChecklistItem(id="ask_office", title=i18n.t("ask_office_title", situation.language),
                         detail=i18n.t("ask_office_detail", situation.language), due_label="", sources=[src])


# The admin dashboard's "clear answer cache" deletes the shared entries and bumps n:answer_gen in Redis; each worker
# drops its in-memory copies when it sees a new generation (checked at most every GEN_CHECK_S seconds).
GEN_CHECK_S = 5.0
_gen = {"value": None, "checked": 0.0}


def _sync_generation() -> None:
    now = time.monotonic()
    if now - _gen["checked"] < GEN_CHECK_S:
        return
    _gen["checked"] = now
    g = store.count("answer_gen")
    if _gen["value"] is not None and g != _gen["value"]:
        _cache.clear()
    _gen["value"] = g


def _cache_get(key: str, ttl_s: float) -> _CacheEntry | None:
    _sync_generation()
    entry = _cache.get(key)
    if entry and time.monotonic() - entry.created_at < ttl_s:
        return entry
    if entry is None and _shared_cache():
        raw = store.get(f"answer:{key}")
        if raw and time.time() - raw["created_wall"] < ttl_s:
            st_raw = raw.get("search_transparency")
            st = [SearchTransparency(**t) for t in st_raw] if st_raw else None
            entry = _CacheEntry(situation=Situation(**raw["situation"]), summary=raw["summary"],
                                items=[ChecklistItem(**i) for i in raw["items"]], form_id=raw["form_id"],
                                created_at=time.monotonic() - (time.time() - raw["created_wall"]),
                                search_transparency=st)
            _cache[key] = entry
            return entry
    return None


def _cache_put(key: str, entry: _CacheEntry, ttl_s: float) -> None:
    _cache[key] = entry
    if _shared_cache():
        st_dict = [t.model_dump() for t in entry.search_transparency] if entry.search_transparency else None
        store.put(f"answer:{key}", {"situation": entry.situation.model_dump(), "summary": entry.summary,
                                    "items": [i.model_dump() for i in entry.items], "form_id": entry.form_id,
                                    "created_wall": time.time(),
                                    "search_transparency": st_dict}, ttl_s)


# Searches run on a shared pool so a speculative search can outlive the request that started it.
_search_pool = ThreadPoolExecutor(max_workers=16, thread_name_prefix="search")
_CITY_HINT = re.compile(
    r"\b(?:to|in|nach|into|до|в|у)\s+([A-ZÄÖÜА-ЯЁІЇЄҐ][\wäöüßа-яёіїєґ-]+(?:\s+am\s+Main)?)",
    re.IGNORECASE,
)


def guess_city(message: str) -> str:
    """Cheap city guess for the speculative search: 'to/in <City>' first, else any known city named, else Berlin."""
    known = set(CITY_DOMAINS) | set(CITY_ALIASES) | {"berlin"}
    for m in _CITY_HINT.finditer(message):
        if city_key(m.group(1)) in known:
            return m.group(1)
    low = message.lower()
    hits = [(low.rfind(c), c) for c in known if re.search(rf"\b{re.escape(c)}\b", low)]
    return max(hits)[1].title() if hits else "Berlin"


def registration_query(cn: str) -> str:
    """The address-registration search: the anmeldung case type's first query (even when the type is off: other
    goals still need it as a prerequisite), else ANMELDUNG_QUERY."""
    t = next((t for t in live_config.case_types() if t["id"] == "anmeldung"), None)
    q = t["search_queries"][0] if t and t["search_queries"] else ANMELDUNG_QUERY
    return case_types.format_query(q, cn)


def type_queries(service: str, case_type: str | None = None) -> list[str] | None:
    """Search queries of the case type ({city} placeholder); None when no enabled type is configured for it."""
    t = live_config.case_type(case_type or service)
    if t is None:
        return None if case_type or service not in SERVICE_QUERIES else [SERVICE_QUERIES[service]]
    return t["search_queries"]


def search_plan(service: str, city: str | None, topic: str, case_type: str | None = None) -> list[str]:
    """city None/empty: a nationwide topic (no city in the queries)."""
    cn = city_name(city) if city else ""
    reg_query = registration_query(cn)
    qs = type_queries(service, case_type) if service != "anmeldung" else None
    raw_query = qs[0] if qs else None
    query = raw_query.replace("{city}", cn) if raw_query else f"{topic} {cn} Unterlagen Frist"
    query = re.sub(r"\s+", " ", query).strip()
    if service == "bank_account":
        low = topic.lower()
        if "sperrkonto" in low or ("blocked" in low and "account" in low):
            query = "Sperrkonto eröffnen als Student Voraussetzungen Unterlagen"
    return [reg_query] if service == "anmeldung" else [query, reg_query]


def _merge_pages(*groups: list[Page], limit: int = 4) -> list[Page]:
    seen, out = set(), []
    for group in groups:
        for p in group:
            if p.url not in seen and len(out) < limit:
                seen.add(p.url)
                out.append(p)
    return out


def _cached_response(entry: _CacheEntry, req: AskRequest, today: date, step, defer,
                     answer_time_ms: int = 0, situation: Situation | None = None) -> AskResponse:
    """situation: the freshly understood one (situation-cache hit); the cached one is used for exact hits."""
    if not allow_stubs():
        require("GEMINI_API_KEY", "Gemini", gemini.IMPLEMENTED)
        require("TAVILY_API_KEY", "Tavily", tavily.IMPLEMENTED)
    cached_situation = (situation or entry.situation).model_copy(deep=True)
    if req.move_in_date:
        cached_situation.move_in_date = req.move_in_date
    cached_items = [i.model_copy(deep=True) for i in entry.items]
    cached_items = apply_deadlines(cached_items, cached_situation, today)
    step("done", f"Done: {len(cached_items)} steps, every one linked to its source")

    case_id = _create_case(cached_situation, cached_items, entry.form_id, defer,
                           answer_time_ms=answer_time_ms,
                           form_fn=lambda: _prefill_form(req.message, entry.form_id))
    cached_st = [t.model_copy(deep=True) for t in entry.search_transparency] if entry.search_transparency else None
    return AskResponse(
        case_id=case_id,
        situation=cached_situation,
        answer=entry.summary,
        checklist=cached_items,
        form_id=entry.form_id,
        mode={"gemini": "cached", "tavily": "cached", "clickhouse": clickhouse.mode()},
        search_transparency=cached_st,
    )


def _prefill_form(message: str, form_id: str) -> dict[str, Any]:
    """Form fields Gemini can read from the message (sensitive keys are filtered in map_fields)."""
    if not form_id or form_id == "not-supported":
        return {}
    # Same message + form = same fields: repeated questions (the demo sentence) skip this Gemini call.
    key = f"mapf:{form_id}:{_cache_key(message)}"
    lease = None
    if is_cache_enabled():
        # Runs after the answer is sent, before the case write: wait briefly for an identical in-flight prefill.
        cached, lease = singleflight.lead_or_wait(key, lambda: store.get(key), wait_s=4, kind="map_fields")
        if cached is not None:
            metrics.inc("bbh_cache_total", cache="map_fields", result="hit")
            return cached
    metrics.inc("bbh_cache_total", cache="map_fields", result="miss")
    try:
        fields = gemini.map_fields(message, form_id)
        if not isinstance(fields, dict):
            return {}
        if is_cache_enabled():
            # Empty = nothing to prefill (or a failed call, which map_fields swallows): remember it briefly too,
            # otherwise every repeat of a question without personal details costs a Gemini call.
            store.put(key, fields, MAP_FIELDS_TTL_S if fields else 600)
        return fields
    except Exception as e:
        log.warning("map_fields failed: %s", type(e).__name__)
        return {}
    finally:
        if lease:
            lease.release()


def _create_case(situation: Situation, items: list[ChecklistItem], form_id: str, defer,
                 answer_time_ms: int = 0, form_fn: Callable[[], dict[str, Any]] | None = None) -> str:
    """Store the case. With defer (a background-task runner), the form prefill (a Gemini call) and the
    ClickHouse write happen after the answer is sent; the case id is generated here so the response does not
    wait for them. Without defer, both run inline."""
    data = {"situation": situation.model_dump(), "checklist": [i.model_dump() for i in items], "form_id": form_id}

    def with_form() -> dict[str, Any]:
        form = form_fn() if form_fn else {}
        if not isinstance(form, dict):
            form = {}
        if form_id and form_id != "not-supported":
            missing = fp.missing_required(form_id, fp.build_fields(form_id, form, set()))
        else:
            missing = []
        base = {**data, "missing_documents": missing, "answer_time_ms": answer_time_ms}
        return {**base, "form": form} if form else base

    if defer is None:
        return clickhouse.create_case(with_form())
    case_id = uuid.uuid4().hex[:12]

    def write() -> None:
        try:
            clickhouse.create_case(with_form(), case_id=case_id)
        except Exception as e:
            log.error("background case write failed for %s: %s: %s", case_id, type(e).__name__, str(e)[:200])

    defer(write)
    return case_id


def ask(req: AskRequest, today: date | None = None, progress=None,
        on_item: Callable[[ChecklistItem], None] | None = None, defer=None) -> AskResponse:
    """progress(kind, text) is called with live steps (understand/search/found/write/done) for the streaming UI.
    on_item(item) receives each checklist item as soon as Gemini has written it (streamed; already sourced and
    with its deadline). The returned AskResponse stays the authoritative, complete answer.
    defer(fn) runs fn after the response is sent (case write); without it, the case is written inline."""
    step = progress or (lambda kind, text: None)
    start_time = time.monotonic()
    budget_s = live_config.ask_budget_s()  # admin setting, else ASK_BUDGET_S (60): Gemini needs ~10-20 s

    def rem() -> float:
        return max(1.0, budget_s - (time.monotonic() - start_time))

    today = today or date.today()
    reason = safety.injection_reason(req.message)
    if reason:                                   # no provider call, no case
        metrics.inc("bbh_blocked_messages_total", reason=reason)
        return AskResponse(case_id="", situation=Situation(service="out_of_scope", topic="blocked"),
                           answer=safety.BLOCKED_ANSWER, checklist=[], form_id="", mode=integration_modes())
    cacheable_message = not req.clarify and is_cache_enabled() and len(req.message.strip()) <= MAX_CACHED_MESSAGE
    queue_said = []

    def on_queue(seconds: int) -> None:
        if not queue_said:
            queue_said.append(seconds)
            step("queue", f"High demand right now: your answer starts in about {seconds} s…")

    token = providers.on_queue.set(on_queue)
    lease = None
    try:
        if cacheable_message:
            ck = _cache_key(req.message)
            entry, lease = singleflight.lead_or_wait(
                f"answer:{ck}", lambda: _cache_get(ck, answer_ttl()), wait_s=COALESCE_WAIT_S, kind="answer",
                on_wait=lambda: step("queue", "Someone just asked the same question: sharing that answer…"))
            metrics.inc("bbh_cache_total", cache="answer", result="hit" if entry else "miss")
            if entry:
                return _cached_response(entry, req, today, step, defer, int((time.monotonic() - start_time) * 1000))
        return _ask_live(req, today, step, on_item, defer, rem, cacheable_message, start_time)
    finally:
        if lease:
            lease.release()
        providers.on_queue.reset(token)


def _ask_live(
    req: AskRequest, today: date, step, on_item, defer, rem, cacheable_message: bool, start_time: float
) -> AskResponse:
    # Speculative search: start the likely Tavily searches from the raw message while Gemini reads it.
    speculative: dict[tuple[str, str], Future] = {}
    # search on the goal, not the follow-up answers under "About me:"
    goal_text = req.message.split("\n\n" + ABOUT_ME)[0].strip()
    guessed_service, guessed_city = classify(req.message), guess_city(req.message)
    if not req.clarify and guessed_service != "out_of_scope" and not get_city_documents(guessed_city, guessed_service):
        spec_domains = city_domains(guessed_city)
        for q in search_plan(guessed_service, guessed_city, goal_text[:150]):
            speculative[(q, city_key(guessed_city))] = _search_pool.submit(
                lambda q=q, dom=spec_domains: tavily.search_official(q, domains=dom))

    step("understand", "Understanding your question…")
    situation = gemini.understand(req.message, today=today, timeout=rem())
    
    if situation.move_in_date:
        try:
            d = date.fromisoformat(situation.move_in_date)
            if abs((d - today).days) > 365 and not re.search(r'\b(19|20)\d{2}\b', req.message):
                situation.move_in_date = None
        except ValueError:
            situation.move_in_date = None

    clean_queries(situation)
    resolve_city(situation, goal_text, guessed_city)
    destination = (req.destination_city or "").strip()
    if req.clarify and destination:
        situation.to_city = destination
        situation.city_assumed = False
    if req.clarify and req.city_unknown and situation.city_assumed:
        # "I don't know yet": a nationwide plan (federal sources), never an invented city
        situation.to_city, situation.city_assumed, situation.needs_city = None, False, False
    coming_from_abroad = origin_type(situation) != "de" and not is_leaving(situation, req.message)
    if (req.clarify and not req.city_unknown and (situation.service == "anmeldung" or coming_from_abroad)
            and not re.search(r"abmeldung|deregister", req.message, re.I)
            and not is_leaving(situation, req.message)
            and (not situation.to_city or situation.city_assumed)):
        return AskResponse(case_id="", situation=situation, answer="", checklist=[], form_id="",
                           mode=integration_modes(), clarification="destination_city")

    step("understood", f"Topic: {(situation.topic or situation.service).replace('_', ' ')}"
                       + (f" · {situation.from_city} → {situation.to_city}" if situation.from_city else
                          (f" · {situation.to_city}" if situation.to_city else "")))
    if situation.service == "out_of_scope":      # no search, no checklist, no case
        return AskResponse(case_id="", situation=situation, answer=OUT_OF_SCOPE, checklist=[], form_id="",
                           mode=integration_modes())
    if req.move_in_date:
        situation.move_in_date = req.move_in_date
    if req.language:                               # the UI language picker overrides detection
        situation.language = req.language.lower()
    city = situation.to_city   # None: a nationwide topic, federal sources only

    skey = situation_key(situation) if is_cache_enabled() else None
    sit_lease = None
    if skey:
        entry, sit_lease = singleflight.lead_or_wait(
            f"sit:{skey}", lambda: _cache_get(f"sit:{skey}", SITUATION_TTL_S), wait_s=COALESCE_WAIT_S,
            kind="situation",
            on_wait=lambda: step("queue", "Someone in the same situation just asked: sharing that answer…"))
        metrics.inc("bbh_cache_total", cache="situation", result="hit" if entry else "miss")
        if entry:
            if cacheable_message:   # the next identical message skips understand (a Gemini call) as well
                own = situation.model_copy(deep=True)
                own.move_in_date = None if req.move_in_date else own.move_in_date
                _cache_put(_cache_key(req.message), _CacheEntry(
                    situation=own, summary=entry.summary, items=[i.model_copy(deep=True) for i in entry.items],
                    form_id=entry.form_id, created_at=time.monotonic()), SITUATION_TTL_S)
            ans_time = int((time.monotonic() - start_time) * 1000)
            return _cached_response(entry, req, today, step, defer, ans_time, situation=situation)
    try:
        return _answer(req, today, step, on_item, defer, rem, cacheable_message, situation, start_time, city, skey,
                       guessed_service, guessed_city, speculative)
    finally:
        if sit_lease:
            sit_lease.release()


VISA_DOMAINS = ["auswaertiges-amt.de", "digital.diplo.de", "make-it-in-germany.com"]
_VISA_Q = re.compile(r"\bvisum|\bvisa\b|einreise|blaue karte|blue card|chancenkarte", re.IGNORECASE)
_REG_Q = re.compile(r"^anmeldung\b|wohnsitz anmelden|anmeldung (wohnung|wohnsitz)|meldebescheinigung|ummeldung",
                    re.IGNORECASE)


def _host(url: str) -> str:
    return url.split("/")[2].removeprefix("www.").split(":")[0].lower() if "//" in url else ""


def _in_domains(p: Page, domains: list[str]) -> bool:
    h = _host(p.url)
    return any(h == d or h.endswith("." + d) for d in domains)


def _official_only(pages: list[Page], domains: list[str]) -> list[Page]:
    """Pages on the allowed domains, URL-normalised and deduplicated (copies: search results are cached)."""
    out, seen = [], set()
    for p in pages:
        if _in_domains(p, domains):
            url = normalise_url(p.url)
            if url not in seen:
                seen.add(url)
                out.append(p if url == p.url else p.model_copy(update={"url": url}))
    return out


def plan_queries(situation: Situation, city: str | None, topic: str, leaving: bool,
                 reg_needed: bool) -> tuple[list[str], str | None]:
    """(goal queries, registration query). Goal queries: one per part of the goal (understand wrote them in German),
    at most 3; the registration search only when the goal needs a registered address."""
    cn = city_name(city) if city else ""
    reg_q = registration_query(cn) if reg_needed else None
    own = [q.strip()[:200] for q in situation.search_queries if q and q.strip()]
    multi = len(situation.parts) > 1
    if leaving:
        goal = [f"Abmeldung Wohnsitz Wegzug ins Ausland {cn}".strip(), "Rundfunkbeitrag abmelden Wegzug ins Ausland"]
        goal += [q for q in own if "abmeld" not in q.lower()][:1]
    elif situation.service == "anmeldung":
        goal = [q for q in own if not _REG_Q.search(q)][:3] if multi else []
    else:
        base = search_plan(situation.service, city, topic)[0]
        if not city and situation.service not in SERVICE_QUERIES:
            base = f"{topic} Deutschland"
        others = [q for q in own if not _REG_Q.search(q)]
        t = case_type_of(situation)
        if situation.service in SERVICE_QUERIES:
            goal = [base] + (others[:2] if multi else [])
        elif t and t["search_queries"] and not multi:
            # a configured type: understand's own queries for this question first, the type's curated query last
            goal = others[:2] + [case_types.format_query(t["search_queries"][0], cn)]
        else:
            goal = others[:3] or [base]
    seen: set[str] = set()
    goal = [q for q in goal if not (q.lower() in seen or seen.add(q.lower()))][:3]
    if not goal and not reg_q:
        reg_q = registration_query(cn)
    return goal, reg_q


def _answer(req: AskRequest, today: date, step, on_item, defer, rem, cacheable_message: bool,
            situation: Situation, start_time: float, city: str | None, skey: str | None,
            guessed_service: str, guessed_city: str,
            speculative: dict) -> AskResponse:
    goal_text = req.message.split("\n\n" + ABOUT_ME)[0].strip()
    leaving = is_leaving(situation, goal_text)
    reg_needed = registration_needed(situation, leaving)
    form_text = f"{situation.topic or ''} {req.message}" + (" abmeldung" if leaving else "")
    form_id = determine_form_id(city or "", "other" if leaving else situation.service, situation.topic, form_text,
                                case_type=situation.case_type)
    if form_id == "not-supported" and situation.from_city:
        # Deregistration happens in the city you LEAVE (to_city may be abroad or empty).
        leaving_form = forms.determine_form_id(situation.from_city, situation.service, form_text)
        if leaving_form and leaving_form.endswith("-abmeldung"):
            form_id = leaving_form

    search_transparency: list[SearchTransparency] = []
    domains = city_domains(city)
    ctype = case_type_of(situation)
    if ctype:
        off = set(official_domains())
        domains = domains + [d for d in ctype["preferred_domains"] if d not in domains and d in off]
    max_pages = gemini.MAX_PAGES
    reg_pages: list[Page] = []
    pages = get_city_documents(city or "Berlin", situation.service)
    if not pages:
        topic = situation.topic or req.message
        if (situation.service == guessed_service == "other" and city
                and city_key(city) == city_key(guessed_city)):
            topic = goal_text[:150]
        goal_qs, reg_q = plan_queries(situation, city, topic, leaving, reg_needed)
        queries = goal_qs + ([reg_q] if reg_q else [])
        if len(goal_qs) >= 2:
            max_pages = max(gemini.MAX_PAGES, 6)
        for q in queries:
            step("search", f"Searching official sources: “{q}”")
        cn = city_name(city) if city else ""

        def run_query(q: str) -> tuple[str, list[Page]]:
            doms = domains
            if _VISA_Q.search(q) and q is not reg_q:
                visa = _official_only(tavily.search_official(q, domains=VISA_DOMAINS), VISA_DOMAINS)
                if visa:
                    return q, visa
            fut = speculative.get((q, city_key(city))) if city else None
            res = _official_only(fut.result() if fut else tavily.search_official(q, domains=doms), doms)
            if len(res) < 2 and cn and cn.lower() not in q.lower():
                q = f"{q} {cn}"
                step("search", f"Searching official sources again: “{q}”")
                res = _official_only(tavily.search_official(q, domains=doms), doms)
            return q, res

        futures = [_search_pool.submit(run_query, q) for q in queries]
        results = []
        for f in futures:
            final_q, res = f.result()
            search_transparency.append(SearchTransparency(
                query=final_q, pages=[Source(title=p.title, url=p.url, as_of=p.as_of) for p in res]))
            results.append(res)
        goal_results = results[:len(goal_qs)]
        reg_pages = results[len(goal_qs)] if reg_q else []
        topic_pages = [p for r in zip_longest(*goal_results) for p in r if p]   # interleave the goal searches
        found = {_host(p.url) for r in results for p in r}
        step("found", f"Found {sum(len(r) for r in results)} pages on {', '.join(sorted(found)[:5])}")
        if not goal_qs:
            pages = reg_pages[:max_pages]
        elif reg_q:
            first = max_pages - 1 if len(goal_qs) >= 2 else 3
            pages = _merge_pages(topic_pages[:first], reg_pages[:1], topic_pages[first:], reg_pages[1:2],
                                 limit=max_pages)
        else:
            pages = _merge_pages(topic_pages, limit=max_pages)
    elif reg_needed and situation.service != "anmeldung":
        # local docs for a non-anmeldung goal: add the city's registration pages as the prerequisite
        q_reg = registration_query(city_name(city) if city else "")
        reg_pages = get_city_documents(city or "Berlin", "anmeldung")
        if not reg_pages:
            reg_pages = _official_only(tavily.search_official(q_reg, domains=domains), domains)
            search_transparency.append(SearchTransparency(
                query=q_reg, pages=[Source(title=p.title, url=p.url, as_of=p.as_of) for p in reg_pages]))
        pages = _merge_pages(pages, reg_pages[:2], limit=len(pages) + 2)

    step("write", "Reading the pages and writing your checklist…")
    stream_cb = None
    if on_item is not None:
        checked_bring: list[ChecklistItem] = []

        def stream_cb(item: ChecklistItem) -> None:
            # Same rules as the final list: no source -> no item, deadlines from code, checked "bring" step.
            if not item.sources or (not reg_needed and is_register_item(item)):
                return
            shown = item.model_copy(deep=True)
            is_berlin = city_key(situation.to_city or "berlin") == "berlin"
            if situation.service == "anmeldung" and shown.id == "bring" and is_berlin:
                text = f"{shown.title} {shown.detail}".lower()
                if "passport" not in text and "id card" not in text and "ausweis" not in text:
                    checked_bring[:] = checked_bring or [i for i in demo_checklist(pages) if i.id == "bring"]
                    shown = checked_bring[0].model_copy(deep=True)
            [shown] = apply_deadlines(dedupe_sources([shown]), situation, today)
            on_item(shown)

    write_kw = {"registration": reg_needed, "leaving": leaving, "max_pages": max_pages}
    type_kw = {"notes": ctype["checklist_notes"], "must_include": ctype["must_include"]} if ctype else {}
    write_kw.update({k: v for k, v in type_kw.items() if v})
    if stream_cb is not None:
        write_kw["on_item"] = stream_cb
    summary, items = gemini.write_checklist(situation, pages, question=req.message, timeout=rem(), **write_kw)
    items = gate_registration([i for i in items if i.sources], situation, reg_needed, reg_pages)  # no source, no claim
    items = ensure_demo_items(items, situation, pages)

    live = gemini.mode() == "live" and tavily.mode().startswith("live")
    if live and len(items) < 3 and rem() > 15:
        # Thin plan: one broader search (German variants, open web allowed and labelled) and one rewrite.
        extra, st = _broader_pages(situation, city, goal_text, step)
        search_transparency += st
        more = _merge_pages(pages, extra, limit=min(8, len(pages) + 3))
        if len(more) > len(pages):
            step("write", "Reading more pages and completing your checklist…")
            s2, items2 = gemini.write_checklist(situation, more, question=req.message, timeout=rem(),
                                                registration=reg_needed, leaving=leaving, max_pages=len(more),
                                                **{k: v for k, v in type_kw.items() if v})
            items2 = gate_registration([i for i in items2 if i.sources], situation, reg_needed, reg_pages)
            if len(items2) > len(items):
                summary, items, pages = s2, items2, more
    missing = missing_keywords(summary, items, ctype["must_include"]) if ctype and items else []
    if live and missing and rem() > 15:
        # Post-check of the case type's must-include steps: one rewrite that names what is missing.
        step("write", "Completing your checklist…")
        s3, items3 = gemini.write_checklist(situation, pages, question=req.message, timeout=rem(),
                                            registration=reg_needed, leaving=leaving, max_pages=max_pages,
                                            missing=missing, **{k: v for k, v in type_kw.items() if v})
        items3 = gate_registration([i for i in items3 if i.sources], situation, reg_needed, reg_pages)
        items3 = ensure_demo_items(items3, situation, pages)
        if len(missing_keywords(s3, items3, missing)) < len(missing) and len(items3) >= min(3, len(items)):
            summary, items = s3, items3
    if not items and live:
        items = [where_to_ask(situation, pages)]

    summary += forms.coverage_note(city_name(city) if city else "", situation.service, form_id,
                                   local_domains(city))
    items = link_steps(dedupe_sources(items))
    if live:
        summary, items = postcheck.run(summary, items, pages, situation.language)
        items = gate_registration(items, situation, reg_needed, reg_pages)
    items = prefer_sources(items, pages)
    abroad = origin_type(situation) != "de" and not leaving
    items = link_steps(plan_rules.apply(items, situation, goal_text, abroad, is_register_item))
    if situation.city_assumed:
        summary += "\n\n" + i18n.t("assumed_berlin", situation.language)

    is_fallback = (
        "Here is what to do, with the official source for each step." in summary
        or summary.startswith("Here is what official sources say about:")
        or "Rundfunkbeitrag (broadcast fee) is paid per household" in summary
    )
    if (
        is_cache_enabled()
        and situation.service != "out_of_scope"
        and gemini.mode() == "live"
        and tavily.mode().startswith("live")
        and "fell back" not in tavily.mode()
        and not is_fallback
    ):
        cache_situation = situation.model_copy(deep=True)
        if req.move_in_date:
            cache_situation.move_in_date = None
        entry = _CacheEntry(situation=cache_situation, summary=summary,
                            items=[i.model_copy(deep=True) for i in items], form_id=form_id,
                            created_at=time.monotonic(), search_transparency=search_transparency)
        if cacheable_message:
            _cache_put(_cache_key(req.message), entry, answer_ttl())
        if skey:
            _cache_put(f"sit:{skey}", entry, SITUATION_TTL_S)

    items = apply_deadlines(items, situation, today)
    step("done", f"Done: {len(items)} steps, every one linked to its source")

    ans_time = int((time.monotonic() - start_time) * 1000)
    case_id = _create_case(
        situation, items, form_id, defer, answer_time_ms=ans_time,
        form_fn=lambda: _prefill_form(req.message, form_id)
    )
    return AskResponse(case_id=case_id, situation=situation, answer=summary, checklist=items,
                       form_id=form_id, mode=integration_modes(), search_transparency=search_transparency)


_clarify_pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="clarify")


# A case type's fixed questions that the goal already answers are not asked again (#16 of the live test).
# Keyed by question id (app/case_types.py); en/de/ru/uk wording. A match means "the goal says it", never a guess.
_UNSURE = re.compile(r"unsicher|nicht sicher|not sure|unsure|don'?t know|mischform|weiß (ich )?nicht|не уверен|не знаю|"
                     r"не впевнен|не знаю", re.I)
_SAYS = {
    "citizenship": r"citizen|nationalit|passport|staatsangeh|staatsb(ü|ue)rger|eu-b(ü|ue)rger|гражданин|гражданств|"
                   r"паспорт|громадян",
    "purpose": r"\bstud(y|ying|ies|ent)|universit|hochschul|studier|studium|\bwork(ing)?\b|\bjob\b|arbeit|famil|"
               r"asyl|refugee|flucht|учёб|учеб|учить|работ|семь|убежищ|навчан|робот|сім'|притулок",
    "duration": r"\b\d+\s*(years?|months?|weeks?|days?|jahre?n?|monate?n?|wochen|tage?n?|лет|года?|месяц\w*|"
                r"недел\w*|рок(и|ів)|місяц\w*)\b|\b(one|two|three|four|five|a|an|ein\w*|zwei|drei|vier|fünf)\s+"
                r"(years?|months?|jahre?n?|monate?n?)\b|for good|permanent|dauerhaft|навсегда|назавжди",
    "insured_12": r"\b([1-9]\d?|one|two|three|four|five|ein\w*|zwei|drei)\s*(years?|jahre?n?|лет|года?|рок(и|ів))\b|"
                  r"\b(1[2-9]|[2-9]\d)\s*(months?|monate?n?|месяц\w*|місяц\w*)\b",
    "job_end": r"lost (my|the) job|was (fired|laid off|let go|dismissed)|got fired|gekündigt worden|wurde gekündigt|"
               r"wurde entlassen|bin arbeitslos|потерял работу|уволили|меня уволили|втратив роботу|мене звільнили",
    "kind": r"freiberuf|freelance profession|\bgewerbe\b|gewerbetreibend|kleingewerbe|\btrade\b",
    "insurance": r"gesetzlich|privat\w* versich|statutory|private(ly)? insur|krankenkasse|\baok\b|\btk\b|barmer|"
                 r"страхов|страхуван",
    "status": r"citizen|staatsangeh|staatsb(ü|ue)rger|aufenthalts|residence permit|blue card|blaue karte|"
              r"гражданин|гражданств|внж|вид на жительство|громадян|посвідк",
    "work": r"\bemployed\b|angestellt|self-employed|selbstst(ä|ae)ndig|freelanc|unemployed|arbeitslos|"
            r"работаю|не работаю|самозанят|працюю|не працюю",
}
_SAYS = {k: re.compile(v, re.I) for k, v in _SAYS.items()}


def answered_by_goal(qid: str, goal: str, situation: Situation | None) -> bool:
    """True when the goal (or what understand read from it) already answers this fixed question."""
    if qid == "job_end" and re.search(r"\b(will|going to|next|soon|ends?|endet|zum)\b", goal, re.I):
        return False      # the job ends later: keep asking when
    if qid == "kind" and _UNSURE.search(goal):
        return False      # "not sure" is exactly what the question is for
    if qid == "citizenship" and situation and (situation.from_country or "").strip():
        return True
    pattern = _SAYS.get(qid)
    return bool(pattern and pattern.search(goal))


def clarify_questions(message: str, language: str | None = None) -> tuple[tuple, dict | None, Situation | None]:
    """Follow-up questions before answering: (questions as (id, question, options), case type, situation).
    When some enabled case type has its own clarify questions, understand recognises the type while the generic
    Gemini clarify runs in parallel; a recognised type with questions wins in English and in every language all of
    its questions are translated for (case type "i18n"); other languages get the generic, localised questions.
    Otherwise only the generic clarify runs."""
    lang_name = i18n.language_name(language) if language else None

    def generic() -> tuple:
        return gemini.clarify(message, lang_name) if lang_name else gemini.clarify(message)

    if gemini.CLARIFY_MARKER in message or not any(t["clarify_questions"] for t in live_config.enabled_case_types()):
        return generic(), None, None
    ctx = contextvars.copy_context()
    fut_sit = _clarify_pool.submit(ctx.run, gemini.understand, message, date.today(), 5.0)
    fut_gen = _clarify_pool.submit(contextvars.copy_context().run, generic)
    try:
        situation = fut_sit.result(timeout=6.0)
    except Exception:
        situation = None
    t = live_config.case_type(situation.case_type) if situation else None
    lang = (language or (situation.language if situation else "en") or "en").lower()[:2]
    qs = t["clarify_questions"] if t else []
    if qs and (lang == "en" or all(lang in q.get("i18n", {}) for q in qs)):
        goal = message.split("\n\n" + ABOUT_ME)[0]
        qs = [q for q in qs if not answered_by_goal(q["id"], goal, situation)]
        # The type's own questions: the same every time (stable demo cases), translated where configured.
        def loc(q):
            tr = q.get("i18n", {}).get(lang) if lang != "en" else None
            q = {**q, **tr} if tr else q
            return q["id"], q["question"], tuple(q["options"])
        return tuple(loc(q) for q in qs), t, situation
    try:
        return fut_gen.result(timeout=8.0), t, situation
    except Exception:
        return (), t, situation


def missing_keywords(summary: str, items: list[ChecklistItem], keywords: list[str]) -> list[str]:
    """The case type's must-include keywords (alternatives with |) that no step title or detail mentions."""
    text = " ".join(f"{i.title} {i.detail}" for i in items)
    return [k for k in keywords if not case_types.has_keyword(text, k)]


PREFERRED = [  # step title pattern -> domains a step about it should cite when such a page was found
    (re.compile(r"\bvisa\b|\bvisum|einreise|entry permit|віз|виз|تأشيرة|vize", re.IGNORECASE), VISA_DOMAINS),
    (re.compile(r"blue card|blaue karte", re.IGNORECASE), ["make-it-in-germany.com"] + VISA_DOMAINS),
]


def prefer_sources(items: list[ChecklistItem], pages: list[Page]) -> list[ChecklistItem]:
    """A visa step cites a visa source (Auswärtiges Amt, consulate portal, Make it in Germany) when we have one."""
    for item in items:
        for pat, doms in PREFERRED:
            if not pat.search(item.title):
                continue
            if any(_in_domains(Page(title="", url=s.url, content="", as_of=""), doms) for s in item.sources):
                break
            best = next((p for d in doms for p in pages if _in_domains(p, [d])), None)
            if best is not None:
                item.sources = [_src(best)] + item.sources[:1]
            break
    return items


def _broader_pages(situation: Situation, city: str | None, goal_text: str,
                   step) -> tuple[list[Page], list[SearchTransparency]]:
    """Broader German queries (no city, open-web fallback allowed: non-government pages are labelled)."""
    cn = (city_name(city) if city else "").lower()
    base = [re.sub(rf"\b{re.escape(cn)}\b", "", q, flags=re.IGNORECASE).strip() if cn else q
            for q in situation.search_queries if q and q.strip()]
    qs = [f"{q} Voraussetzungen Antrag" for q in base[:2]] or [f"{(situation.topic or goal_text)[:100]} Deutschland "
                                                                "Behörde Antrag"]
    for q in qs:
        step("search", f"Searching more sources: “{q}”")
    futs = [_search_pool.submit(tavily.search_official, q, domains=None) for q in qs]
    pages, st = [], []
    for q, f in zip(qs, futs, strict=False):
        try:
            res = f.result()
        except Exception as e:
            log.warning("broader search failed: %s", type(e).__name__)
            res = []
        st.append(SearchTransparency(query=q, pages=[Source(title=p.title, url=p.url, as_of=p.as_of,
                                                            official=is_official(p.url)) for p in res]))
        pages += res
    return pages, st


def handle_followup(case: dict, message: str, context: str | None = None,
                    history: list[dict] | None = None) -> FollowUpResponse:
    """Answer a follow-up question for an existing case, citing official pages in the answer.
    new_checklist_items stays empty for now (contract allows an empty list)."""
    situation = Situation(**case["situation"])
    city = situation.to_city   # None: a nationwide topic (federal sources only)
    topic = situation.topic or situation.service
    query = f"{message} {topic} {city or ''}".strip()[:300]   # the goal gives a short or sloppy question its meaning
    domains = city_domains(city)
    pages = [p for p in tavily.search_official(query, domains=domains) if _in_domains(p, domains)]
    plan = [i.get("title", "") for i in case.get("checklist") or [] if isinstance(i, dict)]
    answer, sources = gemini.answer_followup(situation, message, pages, context=context, plan=plan,
                                             history=history)
    if sources:
        cited = "\n".join(f"- {s.title}: {s.url} (as of {s.as_of})" for s in sources)
        answer = f"{answer}\n\nSources:\n{cited}"
    return FollowUpResponse(answer=answer, new_checklist_items=[])

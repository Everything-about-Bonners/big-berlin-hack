"""Direct actions per city + service ("Do it directly"): booking page, online service, account step, office phone,
address and opening hours, found on the city's OFFICIAL pages. Owner: lane:core. Contract: GET /api/actions.

discover(city, service):
  cache (24 h, shared store) -> 2 Tavily searches on the city's official domains -> Tavily Extract of the top 3
  pages (full text, links kept) -> Gemini proposes candidates -> verify() keeps only what is literally on the page.

Rules (BRIEF/DECISIONS): nothing is booked or submitted; no invented links or numbers. A URL is kept only when its
host is on the official allowlist (app/domains.py, incl. city sites verified by app/citydomains.py) AND it is a link
on its source page (or is the source page itself). Phone, address and hours are kept only when the exact string is
on the source page. No personal data goes in: the lookup is per city + service and shared between users.
~3 Tavily credits per new city + service (2 searches + 1 extract); a daily cap protects the free tier."""

import logging
import re
from datetime import date
from urllib.parse import urljoin, urlsplit

from app import agent, store
from app.config import allow_stubs, env
from app.domains import is_official
from app.integrations import stub_data, tavily
from app.models import CityAction, CityActions, Source

log = logging.getLogger(__name__)

TTL_S = 24 * 3600
FAIL_TTL_S = 15 * 60          # a failed lookup is retried after 15 min (not on every page view)
MAX_ACTIONS = 8
EXTRACT_PAGES = 3
NEW_LOOKUPS_PER_DAY = 60      # new city+service lookups per day (each ~3 Tavily credits)
URL_KINDS = {"online_service", "account", "booking"}
TEXT_KINDS = {"phone", "address", "hours"}
STEP_OF_KIND = {"booking": "appointment", "phone": "appointment", "address": "appointment", "hours": "appointment",
                "account": "account"}
MAX_LEN = {"online_service": 300, "account": 300, "booking": 300, "phone": 40, "address": 150, "hours": 220}
KIND_ORDER = ["online_service", "account", "booking", "phone", "address", "hours"]
# Service -> German search term. Other services have no city office lookup (yet): empty result, no credits spent.
SERVICE_TERMS = {
    "anmeldung": "Anmeldung Wohnsitz Bürgeramt",
    "wohngeld": "Wohngeld Antrag Wohngeldstelle",
}
QUERIES = (
    "{term} {city} Termin buchen Telefon Adresse Öffnungszeiten",
    "{term} {city} online beantragen Servicekonto BundID",
)
_LINK = re.compile(r"\]\(\s*<?([^)\s>]+)")
_PHONE = re.compile(r"^\+?[\d\s/()\-–.]{3,30}$")


def _norm_url(u: str) -> str:
    p = urlsplit(u.strip())
    host = (p.hostname or "").lower().removeprefix("www.")
    return f"{host}{p.path.rstrip('/')}{'?' + p.query if p.query else ''}"


def _links(page: tavily.Page) -> set[str]:
    """Normalised link targets on the page (relative links resolved), plus the page itself."""
    out = {_norm_url(page.url)}
    for m in _LINK.finditer(page.content):
        target = m.group(1)
        if target.startswith(("mailto:", "tel:", "#", "javascript:")):
            continue
        out.add(_norm_url(urljoin(page.url, target)))
    return out


def _flat(text: str) -> str:
    """Whitespace collapsed, markdown emphasis and escapes removed (text kinds only, never URLs)."""
    text = text.replace(" ", " ").replace("\\", "").replace("**", "").replace("__", "")
    text = re.sub(r"\s+", " ", text).strip()
    return re.sub(r": : ", ": ", text)                 # markdown definition lists ("Montag:\n:   08:00")


def _text_on_page(value: str, page_text: str) -> bool:
    """The exact string is on the page. An address written over several lines may come back joined by commas:
    then every part must be on the page, close together (within 300 characters)."""
    v = _flat(value)
    if v in page_text:
        return True
    parts = [x.strip() for x in v.split(",") if x.strip()]
    if len(parts) < 2:
        return False
    first = page_text.find(parts[0])
    while first >= 0:
        window = page_text[first:first + 300]
        if all(x in window for x in parts[1:]):
            return True
        first = page_text.find(parts[0], first + 1)
    return False


def verify(candidates: list[dict], pages: list[tavily.Page], titles: dict[str, str] | None = None) -> list[CityAction]:
    """Keep only candidates whose value is provably on an official page. Dedupe, order, cap at MAX_ACTIONS."""
    titles = titles or {}
    by_url = {p.url: p for p in pages}
    links = {p.url: _links(p) for p in pages}
    flat = {p.url: _flat(p.content) for p in pages}
    out: list[CityAction] = []
    seen: set[tuple[str, str]] = set()
    for c in candidates:
        kind, value, src_url = c.get("kind"), c.get("value"), c.get("source_url")
        label = c.get("label")
        page = by_url.get(src_url or "")
        if (page is None or not is_official(page.url) or kind not in URL_KINDS | TEXT_KINDS
                or not isinstance(value, str) or not isinstance(label, str)):
            continue
        value, label = value.strip(), _flat(label)[:80]
        if not value or not label or len(_flat(value)) > MAX_LEN[kind]:
            continue
        if kind in URL_KINDS:
            value = urljoin(page.url, value)              # a relative link as written on the page
            on_page = _norm_url(value) in links[page.url] or (value.startswith("http") and value in page.content)
            if not value.startswith(("https://", "http://")) or not is_official(value) or not on_page:
                continue
            value = "https://" + value.split("://", 1)[1]    # same link, secure scheme (official sites serve https)
        else:
            if kind == "phone" and (not _PHONE.match(value) or sum(ch.isdigit() for ch in value) < 3):
                continue
            if not _text_on_page(value, flat[page.url]):
                continue
            value = _flat(value)
        key = (kind, _norm_url(value) if kind in URL_KINDS else re.sub(r"\W", "", value).lower())
        if key in seen:
            continue
        seen.add(key)
        step = STEP_OF_KIND.get(kind) or (c.get("step") if c.get("step") in ("register", "form") else "register")
        out.append(CityAction(kind=kind, label=label, value=value, step=step,
                              source=Source(title=titles.get(page.url) or page.title, url=page.url, as_of=page.as_of)))
    out.sort(key=lambda a: KIND_ORDER.index(a.kind))
    return out[:MAX_ACTIONS]


def checked(city_k: str, service: str) -> list[CityAction]:
    """Hand-checked set (stub_data): Berlin only."""
    if city_k != "berlin":
        return []
    return [CityAction(kind=a["kind"], label=a["label"], value=a["value"], step=a["step"],
                       source=Source(title=a["source"][0], url=a["source"][1], as_of=stub_data.ACTIONS_AS_OF))
            for a in stub_data.BERLIN_ACTIONS.get(service, [])
            if is_official(a["source"][1]) and (a["kind"] not in URL_KINDS or is_official(a["value"]))]


def _merge(first: list[CityAction], more: list[CityAction]) -> list[CityAction]:
    seen = {(a.kind, _norm_url(a.value) if a.kind in URL_KINDS else re.sub(r"\W", "", a.value).lower())
            for a in first}
    out = list(first)
    for a in more:
        k = (a.kind, _norm_url(a.value) if a.kind in URL_KINDS else re.sub(r"\W", "", a.value).lower())
        if k not in seen:
            seen.add(k)
            out.append(a)
    out.sort(key=lambda a: KIND_ORDER.index(a.kind))
    return out[:MAX_ACTIONS]


def _lookup(city: str, service: str, domains: list[str]) -> list[CityAction]:
    """The live part: searches, extract, Gemini, verify. Raises on provider failure."""
    from app.integrations import gemini
    name = agent.city_name(city)
    term = SERVICE_TERMS[service]
    results = [tavily.search_domains(q.format(term=term, city=name), domains, max_results=5) for q in QUERIES]
    # Pages from both searches, interleaved by rank, so each query contributes its best page.
    found: list[tavily.Page] = []
    for rank in range(max(len(r) for r in results)):
        for r in results:
            if rank < len(r) and r[rank].url not in {f.url for f in found} and not r[rank].url.lower().endswith(".pdf"):
                found.append(r[rank])
    top = found[:EXTRACT_PAGES]
    if not top:
        return []
    titles = {p.url: p.title for p in found}
    pages = tavily.extract([p.url for p in top])
    candidates = gemini.extract_actions(name, service, pages)
    return verify(candidates, pages, titles)


def known(city: str, service: str) -> list[CityAction]:
    """What is already known for a city + service (hand-checked set or the 24 h cache), without any lookup:
    for documents built on the server (the arrival packet), which must never spend credits or wait on Tavily."""
    ck = agent.city_key((city or "").strip())
    base = checked(ck, service)
    if base or service not in SERVICE_TERMS:
        return base
    slug = re.sub(r"[^a-z0-9äöüß-]", "", ck.replace(" ", "-"))
    cached = store.get(f"actions:{slug}:{service}") if slug else None
    try:
        return [CityAction(**a) for a in cached["actions"]] if isinstance(cached, dict) else []
    except Exception:
        return []


def discover(city: str, service: str) -> CityActions:
    """Never raises: any failure is an empty list with the reason in mode."""
    city = (city or "").strip()
    ck = agent.city_key(city)
    base = checked(ck, service)
    if service not in SERVICE_TERMS:
        return CityActions(city=city, service=service, actions=[], mode="live (no lookup for this service)")
    if base:      # hand-checked set (Berlin, the demo city): stable, no credits spent
        return CityActions(city=city, service=service, actions=base, mode="live (hand-checked)")
    if not env("TAVILY_API_KEY") or not env("GEMINI_API_KEY"):
        mode = "stub (hand-checked Berlin set only)" if allow_stubs() else "failed (Tavily/Gemini key missing)"
        return CityActions(city=city, service=service, actions=[], mode=mode)
    slug = re.sub(r"[^a-z0-9äöüß-]", "", ck.replace(" ", "-"))
    if not slug:
        return CityActions(city=city, service=service, actions=[], mode="live (no official city site)")
    cache_key = f"actions:{slug}:{service}"
    cached = store.get(cache_key)
    if isinstance(cached, dict) and isinstance(cached.get("actions"), list):
        try:
            acts = [CityAction(**a) for a in cached["actions"]]
            return CityActions(city=city, service=service, actions=_merge(base, acts),
                               mode="live (cached)" if not cached.get("failed") else f"failed ({cached['failed']})")
        except Exception:
            pass
    from app import singleflight
    hit, lease = singleflight.lead_or_wait(cache_key, lambda: store.get(cache_key), wait_s=20, kind="actions")
    if hit is not None:
        return discover(city, service)                   # computed by a parallel request: read it from the cache
    try:
        if len(city) > 60 or not re.match(r"^[a-zA-ZäöüÄÖÜß\s\-]+$", city):
            return CityActions(city=city, service=service, actions=base, mode="live (no official city site)")

        domains = [d for d in agent.local_domains(city) if is_official(f"https://{d}/")]
        if not domains:
            store.put(cache_key, {"actions": [], "failed": None}, TTL_S)
            return CityActions(city=city, service=service, actions=base, mode="live (no official city site)")

        day = f"actions:new:{date.today().isoformat()}"
        if store.incr(day, 2 * 86400) > NEW_LOOKUPS_PER_DAY:
            log.warning("direct actions: daily lookup cap reached")
            return CityActions(city=city, service=service, actions=base, mode="failed (daily lookup cap)")

        try:
            acts = _lookup(city, service, domains)
        except Exception as e:
            reason = type(e).__name__
            log.warning("direct actions lookup failed for %s/%s: %s", ck, service, reason)
            store.put(cache_key, {"actions": [], "failed": reason}, FAIL_TTL_S)
            return CityActions(city=city, service=service, actions=base, mode=f"failed ({reason})")
        store.put(cache_key, {"actions": [a.model_dump() for a in acts], "failed": None}, TTL_S)
        log.info("direct actions for %s/%s: %d verified", ck, service, len(acts))
        return CityActions(city=city, service=service, actions=_merge(base, acts), mode="live")
    finally:
        if lease is not None:
            lease.release()

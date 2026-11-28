"""Official city site for cities outside the hand-checked list (agent.CITY_DOMAINS), e.g. Leipzig -> leipzig.de.

Candidates are built from the city name only (<city>.de, stadt-<city>.de, hansestadt-<city>.de,
landeshauptstadt-<city>.de); ONE Tavily search restricted to those candidates verifies that a candidate is the
city's own administration site (the result page names the city and an administration word). The verdict (also
"none found") is cached in the shared store for 7 days. A verified domain is treated as official from then on;
any domain not built from the city's name (portals, newspapers, tourism sites) is never accepted."""

import logging
import re
import threading
import time
import unicodedata
from datetime import date

import httpx

from app import store
from app.config import IntegrationError

log = logging.getLogger(__name__)
TTL_S = 7 * 24 * 3600
NONE_TTL_S = 24 * 3600
PREFIXES = ("", "stadt-", "hansestadt-", "landeshauptstadt-", "universitaetsstadt-")
ADMIN_WORDS = re.compile(r"stadt|rathaus|verwaltung|bürger|buerger|amt\b|ämter|behörde|landeshauptstadt|hansestadt|"
                         r"oberbürgermeister|dienstleistung", re.IGNORECASE)
_local: dict[str, tuple[float, list[str]]] = {}   # per-process copy for 10 min
_lock = threading.Lock()


def slugs(city: str) -> list[str]:
    """'Lüneburg' -> ['lueneburg', 'luneburg']; 'Frankfurt (Oder)' -> ['frankfurt-oder']."""
    c = re.sub(r"[()]", " ", (city or "").strip().lower())
    c = re.sub(r"\s+", "-", c.strip())
    a = c.replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss")
    b = "".join(ch for ch in unicodedata.normalize("NFKD", c) if not unicodedata.combining(ch)).replace("ß", "ss")
    out = []
    for s in (a, b):
        s = re.sub(r"[^a-z0-9-]", "", s)
        if s and s not in out:
            out.append(s)
    return out


def candidates(city: str) -> list[str]:
    return [f"{p}{s}.de" for s in slugs(city) for p in PREFIXES]


def registrable(host: str, cands: list[str]) -> str | None:
    host = host.lower().removeprefix("www.")
    for c in cands:
        if host == c or host.endswith("." + c):
            return c
    return None


def _search(query: str, include_domains: list[str]) -> list[dict]:
    from app.integrations import tavily
    key = tavily.require("TAVILY_API_KEY", "Tavily", tavily.IMPLEMENTED)
    if not key:
        return []
    try:
        r = tavily._client.post(tavily.SEARCH_URL, headers={"Authorization": f"Bearer {key}"},
                                json={"query": query, "max_results": 5, "include_domains": include_domains})
        r.raise_for_status()
        return r.json().get("results") or []
    except (httpx.HTTPError, ValueError, IntegrationError) as e:
        log.warning("city domain search failed: %s", type(e).__name__)
        raise


def verify(city: str, results: list[dict]) -> list[str]:
    cands = candidates(city)
    name = (city or "").strip().lower()
    found: list[str] = []
    for item in results:
        dom = registrable((item.get("url") or "").split("/")[2] if "//" in (item.get("url") or "") else "", cands)
        if not dom or dom in found:
            continue
        text = f"{item.get('title') or ''} {item.get('content') or ''}"
        if name.split()[0] in text.lower() and ADMIN_WORDS.search(text):
            found.append(dom)
    return found[:1]


def discover(city: str) -> list[str]:
    """Verified official domain(s) of the city, [] when none (or the search is unavailable)."""
    from app import domains
    ss = slugs(city)
    if not ss:
        return []
    key = ss[0]
    hit = _local.get(key)
    if hit and hit[0] > time.time():
        domains.add_discovered(hit[1])
        return hit[1]
    cached = store.get(f"citydom:{key}")
    if cached is None:
        with _lock:
            day = f"citydom:new:{date.today().isoformat()}"
            if store.incr(day, 2 * 86400) > 100:
                log.warning("city domain discovery: daily cap reached")
                return []
            try:
                res = _search(f"Stadt {city} Bürgerservice Rathaus offizielle Seite", candidates(city))
            except Exception:  # noqa: BLE001 - discovery is best effort, retried on the next request
                return []
            cached = verify(city, res)
            store.put(f"citydom:{key}", cached, TTL_S if cached else NONE_TTL_S)
            log.info("city domain for %s: %s", city, cached or "none")
    cached = [d for d in cached if isinstance(d, str)]
    if len(_local) > 500:
        _local.clear()
    _local[key] = (time.time() + 600, cached)
    domains.add_discovered(cached)
    return cached

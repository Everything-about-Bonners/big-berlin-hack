"""Official government domain allowlist (from docs/amtshelfer.md).

Owner: lane:core
Provides OFFICIAL_DOMAINS and FEDERAL_DOMAINS allowlists. In production / Docker
environments where docs/ is omitted from the image, safe fallbacks are used.
"""

import re
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
AMTSHELFER_DOC = PROJECT_ROOT / "docs" / "amtshelfer.md"

FEDERAL_DOMAINS = [
    "bafin.de",
    "bundesbank.de",
    "auswaertiges-amt.de",
    "verwaltung.bund.de",
    "id.bund.de",
    "fimportal.de",
    "gesetze-im-internet.de",
    "arbeitsagentur.de",
    "familienportal.de",
    "bmfsfj.de",
    "bzst.de",
    "elster.de",
    "rundfunkbeitrag.de",
    "bafög.de",
    "bafoeg-digital.de",
    "xn--bafg-7qa.de",
    # immigration: visa, residence permit, study, work, recognition
    "make-it-in-germany.com",
    "bamf.de",
    "daad.de",
    "study-in-germany.de",
    "digital.diplo.de",
    "anerkennung-in-deutschland.de",
]

STATE_DOMAINS = [
    "l-bank.de",
    "ms.niedersachsen.de",
    "brandenburg.de",
    "schleswig-holstein.de",
    "regierung-mv.de",
    "fs.egov.sachsen.de",
]

DEFAULT_OFFICIAL_DOMAINS = [
    "arbeitsagentur.de",
    "auswaertiges-amt.de",
    "bafoeg-digital.de",
    "bafög.de",
    "bafin.de",
    "berlin.de",
    "bielefeld.de",
    "bmfsfj.de",
    "bonn.de",
    "brandenburg.de",
    "buergerservice.bremen.de",
    "bundesbank.de",
    "bzst.de",
    "dortmund.de",
    "dresden.de",
    "elster.de",
    "familienportal.de",
    "fhh1.hamburg.de",
    "fimportal.de",
    "frankfurt.de",
    "fs.egov.sachsen.de",
    "gesetze-im-internet.de",
    "hamburg.de",
    "id.bund.de",
    "karlsruhe.de",
    "l-bank.de",
    "ms.niedersachsen.de",
    "muenchen.de",
    "regierung-mv.de",
    "rundfunkbeitrag.de",
    "schleswig-holstein.de",
    "service.berlin.de",
    "serviceportal.gemeinsamonline.de",
    "service-bw.de",
    "wohnsitzanmeldung.gov.de",
    "wohnsitzanmeldung.de",
    "stadt-koeln.de",
    "stadt-muenster.de",
    "stadt.muenchen.de",
    "verwaltung.bund.de",
    "xn--bafg-7qa.de",
    "make-it-in-germany.com",
    "bamf.de",
    "daad.de",
    "study-in-germany.de",
    "digital.diplo.de",
    "anerkennung-in-deutschland.de",
]


def get_official_domains(doc_path: Path = AMTSHELFER_DOC) -> list[str]:
    """Parse allowlist from docs/amtshelfer.md, falling back to DEFAULT_OFFICIAL_DOMAINS."""
    try:
        if doc_path.is_file():
            content = doc_path.read_text(encoding="utf-8")
            match = re.search(r"## Domain allowlist for the agent\s*```(?:text)?\n(.*?)```", content, re.DOTALL)
            if match:
                domains_text = match.group(1)
                domains = [d.strip() for d in domains_text.replace("\n", ",").split(",") if d.strip()]
                all_domains = set(domains)
                for d in domains:
                    try:
                        idna_d = d.encode("idna").decode("ascii")
                        if idna_d != d:
                            all_domains.add(idna_d)
                    except Exception:
                        pass
                return sorted(list(all_domains))
    except Exception:
        pass

    return list(DEFAULT_OFFICIAL_DOMAINS)


OFFICIAL_DOMAINS = get_official_domains()   # defaults from docs/amtshelfer.md

# Live settings, edited in the team app's admin dashboard; mounted read-only into the container (app/live_config.py).
DEFAULT_SETTINGS = {"official_domains": None, "web_fallback": True, "min_official": 3}
_settings_cache: dict = {}


def settings() -> dict:
    """Current settings (re-read at most every 10 s, so admin changes apply without a deploy)."""
    from app import live_config

    data = dict(DEFAULT_SETTINGS)
    cur = live_config.raw()
    for k in DEFAULT_SETTINGS:
        if k in cur:
            data[k] = cur[k]
    if not isinstance(data["official_domains"], list) or not all(isinstance(d, str) for d in data["official_domains"]):
        data["official_domains"] = None
    if not isinstance(data["web_fallback"], bool):
        data["web_fallback"] = True
    if isinstance(data["min_official"], bool) or not isinstance(data["min_official"], int):
        data["min_official"] = 3
    return data


_discovered: set[str] = set()   # verified official city sites (app/citydomains.py), official for every request


def add_discovered(doms: list[str]) -> None:
    new = {d.lower() for d in doms if d} - _discovered
    if new:
        _discovered.update(new)
        _settings_cache.pop("domains_list", None)


def official_domains() -> list[str]:
    st = settings()
    curr_src = st.get("official_domains")
    if _settings_cache.get("domains_list") is not None and _settings_cache.get("domains_src") == curr_src:
        return _settings_cache["domains_list"]
    doms = curr_src or OFFICIAL_DOMAINS
    out = set(d.strip().lower() for d in doms if d.strip()) | _discovered
    for d in list(out):
        try:
            out.add(d.encode("idna").decode("ascii"))
        except Exception:
            pass
    res = sorted(out)
    _settings_cache["domains_src"] = curr_src
    _settings_cache["domains_list"] = res
    return res


def is_official(url: str) -> bool:
    """Return True if the URL host matches an official government domain."""
    host = re.sub(r"^https?://(www\.)?", "", url).split("/")[0].split(":")[0].lower()
    doms = official_domains()
    return any(host == d or host.endswith("." + d) for d in doms)

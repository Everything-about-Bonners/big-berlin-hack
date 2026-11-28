"""Official government domain allowlist (from docs/amtshelfer.md).

Owner: lane:core
Provides OFFICIAL_DOMAINS and FEDERAL_DOMAINS allowlists. In production / Docker
environments where docs/ is omitted from the image, safe fallbacks are used.
"""

import json
import os
import re
import time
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
    "stadt-koeln.de",
    "stadt-muenster.de",
    "stadt.muenchen.de",
    "verwaltung.bund.de",
    "xn--bafg-7qa.de",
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

# Live settings, edited in the team app's admin section; mounted read-only into the container.
SETTINGS_PATH = Path(os.environ.get("APP_SETTINGS_PATH", "/srv/app/config/settings.json"))
DEFAULT_SETTINGS = {"official_domains": None, "web_fallback": True, "min_official": 3}
_settings_cache: dict = {"t": 0.0, "data": dict(DEFAULT_SETTINGS)}


def settings() -> dict:
    """Current settings (re-read every 15 s, so admin changes apply without a deploy)."""
    now = time.time()
    if now - _settings_cache["t"] > 15:
        data = dict(DEFAULT_SETTINGS)
        try:
            if SETTINGS_PATH.is_file():
                data.update(json.loads(SETTINGS_PATH.read_text(encoding="utf-8")))
        except Exception:
            pass
        _settings_cache.update(t=now, data=data)
    return _settings_cache["data"]


def official_domains() -> list[str]:
    st = settings()
    curr_src = st.get("official_domains")
    if _settings_cache.get("domains_list") is not None and _settings_cache.get("domains_src") == curr_src:
        return _settings_cache["domains_list"]
    doms = curr_src or OFFICIAL_DOMAINS
    out = set(d.strip().lower() for d in doms if d.strip())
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

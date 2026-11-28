"""Tavily: finds and extracts OFFICIAL pages (service.berlin.de, gesetze-im-internet.de, ...).
Owner: lane:core. Live implementation: POST https://api.tavily.com/search with include_domains."""

from datetime import date

from pydantic import BaseModel

from app.config import key_mode, require
from app.integrations import stub_data

IMPLEMENTED = False
OFFICIAL_DOMAINS = ["service.berlin.de", "berlin.de", "gesetze-im-internet.de", "bundesportal.de"]


class Page(BaseModel):
    title: str
    url: str
    content: str
    as_of: str


def mode() -> str:
    return key_mode(IMPLEMENTED, "TAVILY_API_KEY")


def search_official(query: str, max_results: int = 5) -> list[Page]:
    """Return official pages for the query. Every page carries the date it was fetched (as_of)."""
    key = require("TAVILY_API_KEY", "Tavily", IMPLEMENTED)
    if not IMPLEMENTED or key is None:
        return [Page(as_of=stub_data.AS_OF, **p) for p in stub_data.OFFICIAL_PAGES][:max_results]
    # TODO(core): httpx.post("https://api.tavily.com/search", timeout=TIMEOUT_S, json={...,
    #   "include_domains": OFFICIAL_DOMAINS}) and map results -> Page(as_of=date.today().isoformat())
    raise NotImplementedError(f"live Tavily search not implemented ({date.today()})")

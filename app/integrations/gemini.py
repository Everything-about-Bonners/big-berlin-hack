"""Gemini: understands the user's message (-> Situation) and writes the sourced checklist from
official pages. Owner: lane:core.
PRIVACY RULE: never pass a field marked sensitive in the form schema to any function here."""

import re

from app.config import key_mode, require
from app.integrations import stub_data
from app.integrations.tavily import Page
from app.models import ChecklistItem, Situation, Source

IMPLEMENTED = False
MODEL = "gemini-2.5-flash"

_CITY = r"([A-ZÄÖÜ][a-zäöüß]+(?:[ -][A-ZÄÖÜ][a-zäöüß]+)?)"


def mode() -> str:
    return key_mode(IMPLEMENTED, "GEMINI_API_KEY")


def understand(message: str) -> Situation:
    """Turn free text (any language) into a Situation. Stub: regex for 'from X to Y'."""
    key = require("GEMINI_API_KEY", "Gemini", IMPLEMENTED)
    if IMPLEMENTED and key:
        raise NotImplementedError  # TODO(core): structured output (response_schema=Situation)
    m = re.search(rf"from {_CITY} to {_CITY}", message)
    return Situation(from_city=m.group(1) if m else None, to_city=m.group(2) if m else "Berlin")


def _cite(pages: list[Page], marker: str) -> Source | None:
    """Stub citation: prefer a given (live Tavily) page whose URL contains marker, e.g.
    .../120686/de_plain; else the hand-checked page with its own as_of. Never invents a URL."""
    checked = [Page(as_of=stub_data.AS_OF, **p) for p in stub_data.OFFICIAL_PAGES]
    for p in [*pages, *checked]:
        if marker in p.url:
            return Source(title=p.title, url=p.url, as_of=p.as_of)
    return None


def write_checklist(situation: Situation, pages: list[Page]) -> tuple[str, list[ChecklistItem]]:
    """Return (summary, checklist). Each item must cite at least one of the given pages.
    Deadlines are NOT computed here: the agent fills `due` deterministically afterwards."""
    key = require("GEMINI_API_KEY", "Gemini", IMPLEMENTED)
    if IMPLEMENTED and key:
        raise NotImplementedError  # TODO(core): prompt with pages, JSON output, drop uncited items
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
                      sources=[s for s in (reg,) if s]),
    ]
    origin = f" from {situation.from_city}" if situation.from_city else ""
    summary = (f"You moved{origin} to {situation.to_city or 'Berlin'}. You must register your new address "
               "within 14 days. Here is what to do, with the official source for each step.")
    return summary, items

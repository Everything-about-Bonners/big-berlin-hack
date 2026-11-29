"""Form library: official city forms (app/forms/library, filled by filler.py) plus the federal demo schemas
(kg1, wohngeld) and the "not-supported" marker. Owner: lane:core.

Library form ids are "<city_key>-<service>" (e.g. "dortmund-anmeldung"); their UI schema is the canonical schema of
their service (app/forms/schemas/<service>.json), so the user is asked each canonical field once for any city.
"""

import json
import re
import unicodedata
from functools import cache
from pathlib import Path
from urllib.parse import urlparse

from app.forms import filler
from app.models import FormField, FormSchema

FORMS_DIR = Path(__file__).parent
LEGACY_FILES = {  # federal forms without an official fillable PDF yet: generated demo copy
    "wohngeld": "wohngeld.json",
    "not-supported": "not-supported.json",
}
FORM_FILES = {**{fid: "library" for fid in filler.library()}, **LEGACY_FILES}
CITY_ALIASES = {
    "munich": "muenchen", "muenchen": "muenchen",
    "мюнхен": "muenchen", "мюнхена": "muenchen", "мюнхені": "muenchen",
    "cologne": "koeln", "koeln": "koeln",
    "кельн": "koeln", "кельна": "koeln", "кельні": "koeln", "кёльн": "koeln", "кёльна": "koeln", "кёльне": "koeln",
    "frankfurt am main": "frankfurt", "frankfurt a.m.": "frankfurt", "frankfurt/main": "frankfurt",
    "nuremberg": "nuernberg", "hanover": "hannover",
    "duesseldorf": "duesseldorf", "dusseldorf": "duesseldorf",
    "дюссельдорф": "duesseldorf", "дюссельдорфа": "duesseldorf",
    "hamburg": "hamburg", "гамбург": "hamburg", "гамбурга": "hamburg",
    "берлін": "berlin", "берліна": "berlin", "берліні": "berlin",
    "берлин": "berlin", "берлина": "berlin", "берлине": "berlin",
}
ABMELDUNG_WORDS = ("abmeld", "deregist", "de-regist", "moving abroad", "leaving germany", "move abroad")


def city_key(city: str | None) -> str:
    """'München'/'Munich' -> 'muenchen', 'Köln'/'Cologne' -> 'koeln' (library folder names)."""
    c = (city or "").strip().lower()
    c = CITY_ALIASES.get(c, c)
    c = c.replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss")
    c = "".join(ch for ch in unicodedata.normalize("NFKD", c) if not unicodedata.combining(ch))
    return CITY_ALIASES.get(c, c)


def is_fillable(form_id: str | None) -> bool:
    return bool(form_id) and form_id != "not-supported" and form_id in FORM_FILES


def federal_form(service: str) -> str | None:
    """Forms valid in every city (meta scope "federal", e.g. Kindergeld KG 1 from the Familienkasse)."""
    for fid, lf in filler.library().items():
        if lf.meta.get("scope") == "federal" and lf.service == service and not lf.meta.get("variant"):
            return fid
    return None


def library_form(city: str | None, service: str) -> str | None:
    key = city_key(city)
    for fid, lf in filler.library().items():
        if lf.meta.get("scope") in (None, "city") and lf.meta["city_key"] == key and lf.service == service:
            return fid
    return None


def land_form(land: str | None, service: str) -> str | None:
    """The Land's own form for a service that differs per Bundesland (Wohngeld, Elterngeld)."""
    if not land:
        return None
    for fid, lf in filler.library().items():
        if lf.meta.get("scope") == "land" and lf.meta.get("land_key") == land and lf.service == service:
            return fid
    return None


SEVERAL_HOMES = re.compile(
    r"nebenwohnung|zweitwohnung|zweitwohnsitz|nebenwohnsitz|mehrere wohnungen|weitere wohnung|zwei wohnungen|"
    r"second (home|flat|apartment|residence|address)|secondary (residence|flat|home)|two (flats|homes|apartments)|"
    r"several (flats|homes|apartments)|multiple (flats|homes|apartments|residences)|keep (my|the|our) (old|previous)",
    re.IGNORECASE)


# Goals the understand step reports as service "other" (or a broader service): recognised from topic + message.
SERVICE_WORDS = (
    ("elterngeld", r"elterngeld|parental (allowance|benefit)|elternzeit.*geld|basiselterngeld|elterngeld ?plus"),
    ("kinderzuschlag", r"kinderzuschlag|\bkiz\b|child supplement|child allowance supplement"),
    ("kindergeld", r"kindergeld|child benefit|\bkg ?1\b"),
    ("wohngeld", r"wohngeld|housing (benefit|allowance)|rent (subsidy|allowance|support)|mietzuschuss"),
    ("buergergeld", r"b(ü|ue|u)rgergeld|grundsicherung|jobcenter|unemployment benefit ii|\balg ?(2|ii)\b|"
                    r"hartz|citizen'?s (income|allowance|benefit)|basic income support"),
    ("bafoeg", r"baf(ö|oe|o)g|student (loan|grant|finance|aid)|ausbildungsf(ö|oe)rderung"),
    ("gewerbe", r"gewerbe ?(an|ab|um)?meld|gewerbeschein|register (a|my) (business|trade)|start (a|my) business|"
                r"trade licen[cs]e|gewa ?1|self-employ|freelanc|selbstst(ä|ae)ndig|kleinunternehm"),
    ("rundfunk", r"rundfunk|gez\b|broadcast(ing)? (fee|contribution)|tv licen[cs]e|radio licen[cs]e|"
                 r"beitragsservice"),
    ("steuer_erfassung", r"steuerliche[nr]? erfassung|fragebogen zur steuer|tax registration questionnaire|"
                         r"steuernummer.*(beantrag|bekomm)|(get|apply for) a tax number"),
    ("fuehrerschein", r"f(ü|ue)hrerschein|fahrerlaubnis|driving licen[cs]e|driver'?s licen[cs]e"),
)
DIRECT_SERVICES = {"kindergeld", "wohngeld"}      # Situation.service values that are form services themselves


def detect_service(service: str, text: str = "") -> str:
    """Form service for a goal: the understood service, refined from the words of the goal for "other"."""
    if service in ("other", "bank_account", "out_of_scope") or (service == "anmeldung" and text):
        for svc, pattern in SERVICE_WORDS:
            if re.search(pattern, text or "", re.IGNORECASE):
                if service == "anmeldung" and svc in ("fuehrerschein", "gewerbe", "rundfunk"):
                    continue     # moving + licence/business is still a registration case first
                return svc
    return service


def form_for_service(city: str | None, service: str, land: str | None = None) -> str | None:
    """City form, else the Land's form, else the federal one (or its official online application)."""
    from app.forms.laender import land_of
    return (library_form(city, service) or land_form(land or land_of(city), service)
            or federal_form(service))


def determine_form_id(city: str | None, service: str, text: str = "", land: str | None = None) -> str | None:
    """Official library form for this city and goal, or None. Anmeldung without the city's own registration form
    falls back to its landlord confirmation (Bonn, Köln); the multiple-flats supplement (Beiblatt, Hamburg) only
    when the message mentions a second home: it is never the registration form itself. Services that differ per
    Bundesland (Wohngeld, Elterngeld) use the Land of the city; federal forms are valid everywhere."""
    if service in ("other", "anmeldung") and any(w in (text or "").lower() for w in ABMELDUNG_WORDS):
        if fid := form_for_service(city, "abmeldung", land):
            return fid
    svc = detect_service(service, text)
    if svc not in ("anmeldung", "other", "bank_account", "out_of_scope"):
        return form_for_service(city, svc, land)
    if svc != "anmeldung":
        return None
    svcs = ("anmeldung", "wohnungsgeber") + (("beiblatt",) if SEVERAL_HOMES.search(text or "") else ())
    for s in svcs:
        if fid := library_form(city, s):
            return fid
    return None


def source_domain(form_id: str) -> str:
    return urlparse(filler.get(form_id).meta["source_url"]).netloc.removeprefix("www.")


def is_link(form_id: str | None) -> bool:
    return bool(form_id) and form_id in filler.library() and filler.get(form_id).is_link


def official_label(form_id: str) -> str:
    meta = filler.get(form_id).meta
    version = f", version {meta['stand']}" if meta.get("stand") else ""
    if meta["kind"] == "link":
        return f"Official online application on {source_domain(form_id)}{version}"
    return f"Official form from {source_domain(form_id)}{version}"


def where(form_id: str) -> str:
    """'Berlin' / 'Nordrhein-Westfalen' / 'Deutschland': whose form it is."""
    meta = filler.get(form_id).meta
    return meta.get("land") or meta["city"]


def summary_text(form_id: str, values: dict[str, str]) -> str:
    """The answers we would put into an online application, as plain text to copy (never sensitive values)."""
    lines = []
    for f in load_schema(form_id).fields:
        v = (values.get(f.key) or "").strip()
        if v and not f.sensitive and not f.signature:
            lines.append(f"{f.label_de}: {v}")
    return "\n".join(lines)


def coverage_note(city: str, service: str, form_id: str | None, city_domains: list[str]) -> str:
    """One line for the answer when we cannot fill the city's own registration form."""
    name = (city or "").strip() or "your city"
    where = f" or download it from {city_domains[0]}" if city_domains else ""
    if service != "anmeldung" or (form_id in filler.library() and filler.get(form_id).service == "anmeldung"):
        return ""
    if form_id in filler.library():
        doc = filler.get(form_id)
        return (f"\n\nNote: {name}'s registration form itself is not in our library yet: pick it up at the "
                f"Bürgeramt{where}. We pre-fill the official {doc.meta['title_de']} from {source_domain(form_id)}"
                + (" for your landlord." if doc.service == "wohnungsgeber" else
                   " (only needed if you keep another flat)." if doc.service == "beiblatt" else "."))
    return (f"\n\nNote: we don't have {name}'s official registration form yet. Pick up the form at the "
            f"Bürgeramt{where} and bring it filled in; we never hand out an unofficial copy.")


def documents_for(form_id: str, values: dict[str, str]) -> list[str]:
    """Official documents for a case: the main form first, then (same city) the landlord confirmation and, when a
    previous flat is kept or the new one is a secondary flat, the multiple-flats supplement."""
    if form_id not in filler.library():
        return []
    lf = filler.get(form_id)
    docs = [form_id]
    for extra in lf.meta.get("also") or []:      # e.g. Rundfunkbeitrag: registration + exemption
        if extra in filler.library():
            docs.append(extra)
    if lf.service == "anmeldung":
        if wg := library_form(lf.meta["city_key"], "wohnungsgeber"):
            docs.append(wg)
        several = ((values.get("prev_kept") or "").startswith("yes")
                   or values.get("dwelling_type") == "secondary residence")
        if several and (bb := library_form(lf.meta["city_key"], "beiblatt")):
            docs.append(bb)
    return docs


@cache
def load_schema(form_id: str) -> FormSchema:
    if form_id in filler.library():
        lf = filler.get(form_id)
        meta = lf.meta
        svc = filler.service_schema(meta["service"])
        targets = {} if lf.is_link else filler.secure_targets(form_id)
        fields = [FormField(**{k: v for k, v in f.items() if k in FormField.model_fields},
                            hint=f.get("secure_hint"), target=targets.get(f["key"]))
                  for f in svc["fields"]
                  if not (lf.is_link and f.get("sensitive"))]   # online: typed straight into the official site
        return FormSchema(form_id=form_id, title=f"{meta['title_en']} ({where(form_id)})", title_de=meta["title_de"],
                          source_url=meta["source_url"], as_of=meta["retrieved"],
                          note=f"{official_label(form_id)}. {svc['note']}",
                          fields=fields, kind=meta["kind"],
                          apply_url=meta["source_url"] if lf.is_link else None,
                          source_domain=source_domain(form_id))
    if form_id not in LEGACY_FILES:
        raise KeyError(form_id)
    return FormSchema.model_validate(json.loads((FORMS_DIR / LEGACY_FILES[form_id]).read_text("utf-8")))


def sensitive_keys(form_id: str) -> set[str]:
    return {f.key for f in load_schema(form_id).fields if f.sensitive}

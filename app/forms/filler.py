"""Fill the REAL official PDFs in app/forms/library from canonical field values. Never submits anything.

Library layout (one folder per official form, see docs/ARCHITECTURE.md "Form library"):
  library/<city>/<slug>/form.pdf     original, byte-identical to the government download (sha256 in meta.json)
  library/<city>/<slug>/meta.json    form_id, city, service, titles, source_url, stand, sha256, pages, kind, encrypted
  library/<city>/<slug>/mapping.json canonical value -> AcroForm field rules (kind = acroform)
  library/<city>/<slug>/overlay.json canonical value -> page/x/y text placement (kind = flat)

Rule language (mapping.json "rules" / overlay.json "items"):
  value: template, e.g. "{new_postcode} {new_city}" or "{persons.0.birth_date|date}". Pipes apply named transforms
         (TRANSFORMS below). Empty placeholders are dropped and leftover separators tidied.
  when:  {"key": ["allowed", "values"]} (all must match; "*" = any non-empty value). A rule with only `when`
         ticks a checkbox (or, with `export`, selects that radio option / overlay `mark`).
Sensitive canonical fields (ID numbers, religion) are removed before any rule runs, so they always stay blank.
Signature and date-of-signature fields are never mapped: the user dates and signs by hand.
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime
from functools import cache
from pathlib import Path

from pypdf import PdfReader, PdfWriter
from pypdf.generic import NameObject, NumberObject, TextStringObject

log = logging.getLogger(__name__)
logging.getLogger("pypdf").setLevel(logging.ERROR)   # official PDFs trigger harmless font/xref warnings
FORMS_DIR = Path(__file__).parent
LIBRARY_DIR = FORMS_DIR / "library"
SCHEMA_DIR = FORMS_DIR / "schemas"
SERVICES = ("anmeldung", "wohnungsgeber", "beiblatt", "abmeldung", "kindergeld", "kindergeld_kind")


class FormIntegrityError(RuntimeError):
    """The shipped original PDF does not match its recorded sha256 (never fill a modified form)."""


# ---------------------------------------------------------------- canonical schema

@cache
def vocabulary() -> dict:
    return json.loads((SCHEMA_DIR / "fields.json").read_text("utf-8"))


@cache
def service_schema(service: str) -> dict:
    """Service schema with full field definitions merged in from the shared vocabulary."""
    raw = json.loads((SCHEMA_DIR / f"{service}.json").read_text("utf-8"))
    defs = {f["key"]: f for f in vocabulary()["fields"]}
    fields = [{**defs[f["key"]], "required": f.get("required", False)} for f in raw["fields"]]
    return {"service": service, "note": raw.get("note", ""), "fields": fields}


def sensitive_keys() -> set[str]:
    return {f["key"] for f in vocabulary()["fields"] if f.get("sensitive")}


def canonical_data(values: dict[str, str], secure: dict[str, str] | None = None, child: int | None = None) -> dict:
    """Flat UI values -> canonical dict with persons[0..n] and children[0..n].
    Sensitive keys in `values` (the AI/form path) are always dropped here. Sensitive values only enter through
    `secure`: what the user typed on the verified secure page, merged server-side at download time.
    `child` (0-based) sets `child` / `child_no` for a per-child document such as the Anlage Kind."""
    secret = sensitive_keys()
    flat = {k: str(v).strip() for k, v in values.items() if v and str(v).strip() and k not in secret}
    flat.update({k: str(v).strip() for k, v in (secure or {}).items() if k in secret and v and str(v).strip()})
    children = []
    for n in range(1, vocabulary().get("child_max", 0) + 1):
        c = {k: flat.get(f"child_{n}_{k}", "") for k in vocabulary()["child_keys"]}
        if c["first_name"] or c["birth_date"]:
            children.append(c)
    extra = {"children": children, "children_count": str(len(children)) if children else ""}
    if child is not None and child < len(children):
        extra.update(child=children[child], child_no=str(child + 1))
    persons = []
    for prefix in vocabulary()["person_prefixes"]:
        p = {k: flat.get(prefix + k, "") for k in vocabulary()["person_keys"]}
        if prefix and not (p["family_name"] or p["first_names"]):
            continue        # optional persons only count when they have a name
        persons.append(p)
    return {**flat, **extra, "persons": persons}


# ---------------------------------------------------------------- transforms

def _parse_date(v: str) -> date | None:
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d.%m.%y", "%d/%m/%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(v.strip()[:10], fmt).date()
        except ValueError:
            continue
    return None


def _date_part(fmt: str):
    def f(v: str) -> str:
        d = _parse_date(v)
        return d.strftime(fmt) if d else (v if fmt == "%d.%m.%Y" else "")
    return f


_SEX_DE = {"female": "weiblich", "male": "männlich", "diverse": "divers", "not specified": "ohne Angabe"}
_SEX_CODE = {"female": "W", "male": "M", "diverse": "D", "not specified": "X"}
_MARITAL_DE = {"single": "ledig", "married": "verheiratet", "civil partnership": "Lebenspartnerschaft",
               "divorced": "geschieden", "widowed": "verwitwet"}
_MARITAL_CODE = {"single": "LD", "married": "VH", "civil partnership": "LP", "divorced": "GS", "widowed": "VW"}
_DOC_CODE = {"Personalausweis": "PA", "Reisepass": "RP", "other passport": "RP"}
_DWELLING_DE = {"sole residence": "alleinige Wohnung", "main residence": "Hauptwohnung",
                "secondary residence": "Nebenwohnung"}

TRANSFORMS = {
    "date": _date_part("%d.%m.%Y"),
    "day": _date_part("%d"),
    "month": _date_part("%m"),
    "year": _date_part("%Y"),
    "sex_de": lambda v: _SEX_DE.get(v, v),
    "sex_code": lambda v: _SEX_CODE.get(v, v),
    "marital_de": lambda v: _MARITAL_DE.get(v, v),
    "marital_code": lambda v: _MARITAL_CODE.get(v, v),
    "doc_code": lambda v: _DOC_CODE.get(v, v),
    "dwelling_de": lambda v: _DWELLING_DE.get(v, v),
    "upper": str.upper,
    "geb": lambda v: f"geb. {v}",          # birth name in a combined name field
    "digits": lambda v: re.sub(r"\D", "", v),
    "nospace": lambda v: re.sub(r"\s", "", v).upper(),
}
_PLACEHOLDER = re.compile(r"\{([a-z0-9_.]+)((?:\|[a-z_]+(?::\d+)*)*)\}")


def lookup(data: dict, path: str) -> str:
    cur = data
    for part in path.split("."):
        if isinstance(cur, list):
            idx = int(part)
            cur = cur[idx] if idx < len(cur) else ""
        elif isinstance(cur, dict):
            cur = cur.get(part, "")
        else:
            return ""
    return cur if isinstance(cur, str) else ""


def apply_transform(name: str, value: str) -> str:
    if not value:
        return ""
    if name.startswith("char:"):     # one character of a comb field, e.g. postcode digit boxes
        i = int(name.split(":")[1])
        return value[i] if i < len(value) else ""
    if name.startswith("slice:"):    # part of a split field, e.g. the tax ID in boxes of 2-3-3-3 digits
        a, b = (int(x) for x in name.split(":")[1:3])
        return value[a:b]
    return TRANSFORMS[name](value)


def _tidy(text: str) -> str:
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\(\s*\)", "", text)                  # "( )" left by an empty placeholder
    text = re.sub(r"\s*([,;/|])(\s*[,;/|])+", r"\1", text)  # ", ," -> ","
    text = re.sub(r"\s+,", ",", text)
    return text.strip(" ,;/|-–\n")


def render(template: str, data: dict) -> str:
    def sub(m: re.Match) -> str:
        value = lookup(data, m.group(1))
        for t in filter(None, m.group(2).split("|")):
            value = apply_transform(t, value)
        return value
    return _tidy(_PLACEHOLDER.sub(sub, template))


def condition(when: dict | None, data: dict) -> bool:
    for key, allowed in (when or {}).items():
        value = lookup(data, key)
        if allowed == "*" or allowed == ["*"]:
            if not value:
                return False
        elif value not in allowed:
            return False
    return True


# ---------------------------------------------------------------- library

@dataclass(frozen=True)
class LibraryForm:
    form_id: str
    path: Path
    meta: dict
    rules: list = field(default_factory=list)      # acroform rules or overlay items

    @property
    def city(self) -> str:
        return self.meta["city"]

    @property
    def service(self) -> str:
        return self.meta["service"]

    @property
    def kind(self) -> str:
        return self.meta["kind"]


@cache
def library() -> dict[str, LibraryForm]:
    forms = {}
    for meta_path in sorted(LIBRARY_DIR.glob("*/*/meta.json")):
        meta = json.loads(meta_path.read_text("utf-8"))
        rules_file = "mapping.json" if meta["kind"] == "acroform" else "overlay.json"
        spec = json.loads((meta_path.parent / rules_file).read_text("utf-8"))
        forms[meta["form_id"]] = LibraryForm(meta["form_id"], meta_path.parent, meta,
                                             spec["rules"] if meta["kind"] == "acroform" else spec["items"])
    return forms


def get(form_id: str) -> LibraryForm:
    return library()[form_id]


@cache
def original_bytes(form_id: str) -> bytes:
    lf = get(form_id)
    data = (lf.path / "form.pdf").read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if digest != lf.meta["sha256"]:
        raise FormIntegrityError(f"{form_id}: form.pdf sha256 {digest[:12]}… does not match meta.json")
    return data


def _reader(form_id: str) -> PdfReader:
    reader = PdfReader(io.BytesIO(original_bytes(form_id)))
    if reader.is_encrypted:
        reader.decrypt("")       # AES with an empty user password (Frankfurt, Hamburg)
    return reader


# ---------------------------------------------------------------- filling

def field_values(form_id: str, values: dict[str, str], secure: dict[str, str] | None = None,
                 child: int | None = None) -> dict[str, str]:
    """Rule evaluation only (no PDF): {pdf field name: value}. Checkboxes get their export value."""
    lf = get(form_id)
    data = canonical_data(values, secure, child)
    out: dict[str, str] = {}
    for rule in lf.rules:
        if not condition(rule.get("when"), data):
            continue
        if "value" in rule:
            value = render(rule["value"], data)
            if rule.get("max_len"):
                value = value[: rule["max_len"]]
            if value:
                out[rule["pdf"]] = value
        else:
            out[rule["pdf"]] = rule.get("export", "/On")
    return out


def _full_name(obj) -> str:
    parts = []
    while obj is not None:
        if "/T" in obj:
            parts.append(str(obj["/T"]))
        obj = obj["/Parent"].get_object() if "/Parent" in obj else None
    return ".".join(reversed(parts))


def _export_values(reader: PdfReader) -> dict[str, list[str]]:
    """Checkbox/radio field name -> its non-Off appearance states (the values that tick it)."""
    exports: dict[str, list[str]] = {}
    for page in reader.pages:
        for annot in page.get("/Annots") or []:
            w = annot.get_object()
            ft = w.get("/FT") or (w["/Parent"].get_object().get("/FT") if "/Parent" in w else None)
            if w.get("/Subtype") != "/Widget" or ft != "/Btn" or "/AP" not in w or "/N" not in w["/AP"]:
                continue
            states = exports.setdefault(_full_name(w), [])
            states += [str(k) for k in w["/AP"]["/N"].get_object() if k != "/Off" and str(k) not in states]
    return exports


def _apply_layout(writer: PdfWriter, layout: dict[str, dict]) -> None:
    """Per-rule display tweaks on the filled copy (the library original is never touched): a smaller font
    and/or the multiline flag, for official fields too small for what their label asks for."""
    if not layout:
        return
    for page in writer.pages:
        for annot in page.get("/Annots") or []:
            w = annot.get_object()
            rule = layout.get(_full_name(w))
            if rule is None:
                continue
            target = w if "/T" in w else w["/Parent"].get_object()
            if "font_size" in rule:
                w[NameObject("/DA")] = TextStringObject(f"/Helv {rule['font_size']} Tf 0 g")
            if rule.get("multiline"):
                target[NameObject("/Ff")] = NumberObject(int(target.get("/Ff", 0)) | 4096)


def _rename_fields(writer: PdfWriter, suffix: str) -> None:
    """Give every field of this copy a unique name, so several copies (one Anlage Kind per child) can live in one
    PDF without sharing values. Only the top-level names change; the field structure stays as in the original."""
    for f in writer._root_object["/AcroForm"].get_object().get("/Fields", []):
        f = f.get_object()
        if "/T" in f:
            f[NameObject("/T")] = TextStringObject(f"{f['/T']}{suffix}")


def _drop_xfa(writer: PdfWriter) -> None:
    """Hybrid XFA forms (Familienkasse): Adobe Reader would show the empty XFA layer instead of our AcroForm values."""
    acro = writer._root_object.get("/AcroForm")
    acro = acro.get_object() if acro is not None else None
    if acro is not None and "/XFA" in acro:
        del acro[NameObject("/XFA")]


def fill_acroform(form_id: str, values: dict[str, str], secure: dict[str, str] | None = None,
                  child: int | None = None, suffix: str = "") -> bytes:
    reader = _reader(form_id)
    writer = PdfWriter(clone_from=reader)
    _drop_xfa(writer)
    wanted = field_values(form_id, values, secure, child)
    exports = _export_values(reader)
    resolved = {}
    for name, value in wanted.items():
        states = exports.get(name)
        if states and value == "/On" and "/On" not in states:
            value = states[0]            # checkbox whose "on" state is e.g. /Ja or /AW
        resolved[name] = value
    _apply_layout(writer, {r["pdf"]: r for r in get(form_id).rules if "font_size" in r or r.get("multiline")})
    if resolved:
        for page in writer.pages:
            if page.get("/Annots"):
                writer.update_page_form_field_values(page, resolved, auto_regenerate=False)
    writer.set_need_appearances_writer(True)   # viewers regenerate text appearances (umlauts, fonts)
    if suffix:
        _rename_fields(writer, suffix)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def _latin1(text: str) -> str:
    try:
        return text.encode("latin-1").decode("latin-1")
    except UnicodeEncodeError:
        plain = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
        return plain.encode("latin-1", "replace").decode("latin-1")


def _fit(pdf, text: str, size: float, max_width: float | None) -> float:
    while max_width and size > 5 and pdf.get_string_width(text) > max_width:
        size -= 0.5
        pdf.set_font_size(size)
    return size


def fill_overlay(form_id: str, values: dict[str, str], secure: dict[str, str] | None = None) -> bytes:
    """Flat PDF: draw the values on a transparent page (fpdf2) and merge it onto the original page."""
    from fpdf import FPDF

    reader = _reader(form_id)
    data = canonical_data(values, secure)
    writer = PdfWriter(clone_from=reader)
    by_page: dict[int, list[tuple[dict, str]]] = {}
    for item in get(form_id).rules:
        if not condition(item.get("when"), data):
            continue
        text = item.get("mark", "X") if "value" not in item else render(item["value"], data)
        if text:
            by_page.setdefault(item["page"], []).append((item, text))
    for pno, items in by_page.items():
        page = writer.pages[pno]
        w, h = float(page.mediabox.width), float(page.mediabox.height)
        pdf = FPDF(unit="pt", format=(w, h))
        pdf.set_auto_page_break(False)
        pdf.set_margins(0, 0, 0)
        pdf.add_page()
        pdf.set_text_color(0, 0, 160)
        for item, text in items:
            text = _latin1(text)
            size = item.get("size", 9)
            pdf.set_font("Helvetica", "B" if "mark" in item else "", size)
            _fit(pdf, text, size, item.get("max_width"))
            # overlay.json uses PDF coordinates (origin bottom-left, y = text baseline); fpdf2 uses top-left.
            pdf.text(item["x"], h - item["y"], text)
        page.merge_page(PdfReader(io.BytesIO(bytes(pdf.output()))).pages[0])
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def fill(form_id: str, values: dict[str, str], secure: dict[str, str] | None = None) -> bytes:
    """Fill one official form. `secure` = values from the verified secure page (never from the AI); they fill the
    rules marked "secure". A form with a `bundle` in meta.json (KG 1) gets its per-child parts appended: one filled
    Anlage Kind per child, each with uniquely named fields, all in one PDF."""
    lf = get(form_id)
    if lf.kind != "acroform":
        return fill_overlay(form_id, values, secure)
    main = fill_acroform(form_id, values, secure)
    parts = lf.meta.get("bundle") or []
    if not parts:
        return main
    count = len(canonical_data(values, secure)["children"])
    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(main)))
    for part in parts:
        for i in range(max(count, 1) if part.get("repeat") == "children" else 1):
            copy = fill_acroform(part["form_id"], values, secure, child=i, suffix=f"-{part['suffix']}{i + 1}")
            writer.append(PdfReader(io.BytesIO(copy)))
    writer.set_need_appearances_writer(True)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def mapped_keys(form_id: str) -> set[str]:
    """Canonical keys a form uses (persons.N.key counted as the flat key)."""
    keys = set()
    prefixes = vocabulary()["person_prefixes"]
    for rule in get(form_id).rules:
        refs = [m.group(1) for m in _PLACEHOLDER.finditer(rule.get("value", ""))] + list(rule.get("when", {}))
        for ref in refs:
            parts = ref.split(".")
            if parts[0] == "persons" and len(parts) == 3:
                idx = int(parts[1])
                keys.add((prefixes[idx] if idx < len(prefixes) else f"p{idx + 1}_") + parts[2])
            elif parts[0] == "child" and len(parts) == 2:
                keys.add(f"child_1_{parts[1]}")       # per-child document: same rule for every child
            elif parts[0] in ("children_count", "child_no"):
                continue                              # computed in canonical_data
            else:
                keys.add(ref)
    return keys


def secure_targets(form_id: str) -> dict[str, str]:
    """Sensitive canonical key -> the official field it goes into (from rules marked "secure" with a "label"),
    including per-child bundle parts. Shown next to each input on the secure page."""
    out: dict[str, str] = {}
    lf = get(form_id)
    parts = [(form_id, None)] + [(p["form_id"], p) for p in lf.meta.get("bundle") or []]
    for fid, part in parts:
        for rule in get(fid).rules:
            if not rule.get("secure") or not rule.get("label"):
                continue
            for ref in (m.group(1) for m in _PLACEHOLDER.finditer(rule.get("value", ""))):
                if ref.startswith("child.") and part:
                    for n in range(1, vocabulary().get("child_max", 0) + 1):
                        out.setdefault(f"child_{n}_{ref[6:]}", f"{rule['label']} (Anlage Kind {n})")
                else:
                    out.setdefault(ref, rule["label"])
    return out

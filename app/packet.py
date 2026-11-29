"""The arrival packet ("📦 Download everything"): every filled official form of the person's cases in one download,
plus a cover index and a "What to bring" sheet. Owner: lane:core. Contract: POST /api/packet.

- Which cases: the ones the caller proves are theirs (account session and/or this browser's case tokens, see
  app/profile.py owned_cases). Phone-bound cases shown with only the owner token are left out and counted.
- Values: each case's own form values, gaps filled from the profile (app/profile.py precedence). Secure values
  (tax IDs, IBAN, ID numbers) go into the PDFs server-side, only for cases opened with full access (SMS token or the
  owning account), never through the AI.
- Built in memory for this request only: no file on disk, no shared cache, Cache-Control: no-store.
- format "zip" (default): 00 index + 01 what to bring + one PDF per official document (+ a text summary for forms
  that are filed online). format "pdf": the same as one merged PDF (fields renamed per document, so two forms with
  the same field names never share values).
- The booking / office links come from the hand-checked set or the cache of "Do it directly" (app/actions.known):
  building a packet never starts a paid lookup."""

import io
import logging
import re
import unicodedata
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Header, HTTPException
from fastapi.responses import Response
from fpdf import FPDF
from pydantic import BaseModel, Field
from pypdf import PdfReader, PdfWriter

from app import actions, cases, forms, live_config, profile
from app.cases import CaseRef
from app.forms import filler
from app.forms import preview as fp

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api")
MAX_CASES = 12
FONT_DIRS = (Path(__file__).parent / "forms" / "fonts", Path("/usr/share/fonts/truetype/dejavu"))

# service -> (who gets it, how): "in person" = appointment (bring originals), "post" = send copies, "landlord".
OFFICES = {
    "anmeldung": ("Bürgeramt (registration office)", "in person"),
    "abmeldung": ("Bürgeramt (registration office)", "in person"),
    "beiblatt": ("Bürgeramt, together with your registration", "in person"),
    "wohnungsgeber": ("Your landlord checks, completes and signs it; you bring it to the Bürgeramt", "landlord"),
    "kindergeld": ("Familienkasse of the Bundesagentur für Arbeit", "post"),
    "wohngeld": ("Wohngeldstelle (housing benefit office) of your district or city", "post"),
    "elterngeld": ("Elterngeldstelle of your Land", "post"),
    "kinderzuschlag": ("Familienkasse of the Bundesagentur für Arbeit", "post"),
    "buergergeld": ("Jobcenter", "post"),
    "gewerbe": ("Gewerbeamt (trade office)", "in person"),
    "fuehrerschein": ("Fahrerlaubnisbehörde (driving licence office)", "in person"),
}
DEFAULT_OFFICE = ("The office named on the form", "post")


class PacketRequest(BaseModel):
    cases: list[CaseRef] = Field(default_factory=list, max_length=profile.MAX_CASES)
    format: Literal["zip", "pdf"] = "zip"


@dataclass
class Doc:
    n: int
    filename: str
    form_id: str
    title_de: str
    title_en: str
    where: str
    office: str
    source_url: str
    stand: str
    goal: str
    kind: str                    # "pdf" | "link"
    data: bytes = b""
    filled: int = 0
    secure: int = 0
    error: str = ""


@dataclass
class CaseSheet:
    goal: str
    city: str
    service: str
    office: str
    how: str
    docs: list[Doc] = field(default_factory=list)
    steps: list[dict] = field(default_factory=list)
    bring: list[str] = field(default_factory=list)
    links: list[tuple[str, str]] = field(default_factory=list)


def enabled() -> bool:
    return live_config.flag(profile.FLAG) and live_config.flag("form_filling")


def _slug(text: str, n: int = 48) -> str:
    t = text.replace("ß", "ss").replace("ä", "ae").replace("ö", "oe").replace("ü", "ue")
    t = t.replace("Ä", "Ae").replace("Ö", "Oe").replace("Ü", "Ue")
    t = unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9]+", "-", t).strip("-")[:n].strip("-") or "form"


def _service(case: dict) -> str:
    fid = case.get("form_id")
    if fid in filler.library():
        return filler.get(fid).service
    return (case.get("situation") or {}).get("service") or "other"


def _city(case: dict) -> str:
    sit = case.get("situation") or {}
    return sit.get("to_city") or sit.get("current_city") or ""


def _links(case: dict, service: str, form_id: str | None) -> list[tuple[str, str]]:
    """Booking / online links: hand-checked or cached "Do it directly" actions, else the form's official page."""
    out = [(a.label, a.value) for a in actions.known(_city(case), service)]
    if form_id in filler.library():
        from app import api  # lazy: api imports this module's router via main
        url = api._appointment(form_id)
        meta = filler.get(form_id).meta
        if meta.get("online_url"):
            out.append(("Apply online (official)", meta["online_url"]))
        if url and url not in {v for _, v in out}:
            label = "Book an appointment" if OFFICES.get(service, DEFAULT_OFFICE)[1] == "in person" else \
                "Official page"
            out.append((label, url))
    return out[:8]


def _bring(case: dict, how: str, docs: list[Doc]) -> list[str]:
    papers: list[str] = []
    for item in case.get("checklist") or []:
        for d in item.get("documents") or []:
            d = str(d).strip()
            if d and d.lower() not in {p.lower() for p in papers}:
                papers.append(d)
    out = []
    forms_line = [d.filename for d in docs if d.kind == "pdf" and not d.error]
    if how == "in person":
        if not any(re.search(r"passport|pass\b|ausweis|\bID\b", p, re.IGNORECASE) for p in papers):
            out.append("Originals: passport or ID card of every person on the form")
        if forms_line:
            out.append("The filled forms from this packet, printed and signed by hand: " + ", ".join(forms_line))
        out += [f"{p} (original)" for p in papers]
    else:
        if forms_line:
            out.append("The filled forms from this packet, printed and signed by hand: " + ", ".join(forms_line))
        out += [f"{p} (copy: keep the original)" for p in papers]
        out.append("Copies only: never send originals by post. Keep a copy of everything you send.")
    return out


def collect(owned: list[tuple[dict, str]]) -> tuple[list[CaseSheet], list[Doc]]:
    """Fill every official document of every case. Errors on one document never stop the packet."""
    all_cases = [c for c, _ in owned]
    secure_profile = profile.merge_secure(owned)
    sheets: list[CaseSheet] = []
    docs: list[Doc] = []
    used: set[str] = set()
    ordered = sorted(owned, key=lambda x: x[0].get("created_at") or x[0].get("updated_at") or "")[-MAX_CASES:]
    for case, level in ordered:
        service = _service(case)
        office, how = OFFICES.get(service, DEFAULT_OFFICE)
        goal = cases.summary(case).goal
        sheet = CaseSheet(goal=goal, city=_city(case), service=service, office=office, how=how,
                          steps=list(case.get("checklist") or []))
        form_id = case.get("form_id")
        if forms.is_fillable(form_id) and form_id in filler.library():
            own = case.get("form") or {}
            prof, _ = profile.merge(all_cases, exclude=case["case_id"])
            values = {**own, **profile.prefill(form_id, own, prof)}
            secure = {**secure_profile, **(case.get("secure") or {})} if level == "full" else None
            for fid in forms.documents_for(form_id, values):
                lf = filler.get(fid)
                meta = lf.meta
                svc_office = OFFICES.get(lf.service, (office, how))[0]
                base = f"{len(docs) + 2:02d}-{_slug(meta['title_de'])}-{_slug(forms.where(fid), 20)}"
                name = base + (".txt" if lf.is_link else ".pdf")
                while name in used:
                    name = name.replace(".", "-2.", 1)
                used.add(name)
                doc = Doc(n=len(docs) + 1, filename=name, form_id=fid, title_de=meta["title_de"],
                          title_en=meta["title_en"], where=forms.where(fid), office=svc_office,
                          source_url=meta.get("online_url") or meta["source_url"] if lf.is_link else
                          meta["source_url"], stand=meta.get("stand") or f"retrieved {meta['retrieved']}",
                          goal=goal, kind="link" if lf.is_link else "pdf")
                sens = forms.sensitive_keys(fid) if not lf.is_link else set()
                doc.filled = sum(1 for f in profile.editable(fid) if (values.get(f.key) or "").strip())
                doc.secure = len(sens & set(secure or {}))
                try:
                    if lf.is_link:
                        doc.data = (f"{meta['title_de']}\nOfficial online application: {doc.source_url}\n\n"
                                    "Your answers to copy into it (bank and ID numbers you type only on the "
                                    f"official site):\n\n{forms.summary_text(fid, values)}\n").encode()
                    else:
                        doc.data = fp.render_pdf(fid, values, secure or None)
                except Exception as e:   # integrity failure or a broken mapping: list it, keep going
                    log.error("packet: %s could not be filled: %s", fid, type(e).__name__)
                    doc.error = "could not be filled right now: download it from the case instead"
                docs.append(doc)
                sheet.docs.append(doc)
        sheet.links = _links(case, service, form_id if forms.is_fillable(form_id) else None)
        sheet.bring = _bring(case, how, sheet.docs)
        sheets.append(sheet)
    return sheets, docs


# ---------------------------------------------------------------- generated sheets (fpdf)

class _Sheet(FPDF):
    def __init__(self):
        super().__init__(format="A4")
        self.set_auto_page_break(True, margin=15)
        self.set_margins(16, 16, 16)
        self.unicode = False
        for d in FONT_DIRS:
            reg, bold = d / "DejaVuSans.ttf", d / "DejaVuSans-Bold.ttf"
            if reg.exists() and bold.exists():
                self.add_font("U", "", str(reg))
                self.add_font("U", "B", str(bold))
                self.unicode = True
                break

    def txt(self, text: str) -> str:
        if self.unicode:
            return text
        text = text.replace("–", "-").replace("—", "-").replace("→", "->").replace("•", "-").replace("…", "...")
        return text.encode("latin-1", "replace").decode("latin-1")

    def font(self, size: float, bold: bool = False) -> None:
        self.set_font("U" if self.unicode else "Helvetica", "B" if bold else "", size)

    def para(self, text: str, size: float = 10, bold: bool = False, gap: float = 1.5, color=(0, 0, 0)) -> None:
        self.font(size, bold)
        self.set_text_color(*color)
        self.multi_cell(0, size * 0.5, self.txt(text), align="L", new_x="LMARGIN", new_y="NEXT")
        self.ln(gap)

    def footer(self) -> None:
        self.set_y(-11)
        self.font(7)
        self.set_text_color(120, 120, 120)
        self.cell(0, 5, self.txt(f"BureauCat · we never submit anything for you · page {self.page_no()}"), align="C")


def _person(values: dict[str, str]) -> str:
    return " ".join(v for v in (values.get("first_names"), values.get("family_name")) if v).strip()


def index_pdf(docs: list[Doc], sheets: list[CaseSheet], name: str, locked: int, stamp: str) -> bytes:
    pdf = _Sheet()
    pdf.add_page()
    pdf.para("Your documents · Ihre Unterlagen", 18, True, 2)
    pdf.para(f"{'For ' + name + ' · ' if name else ''}made {stamp} · {len(sheets)} case(s), {len(docs)} "
             "official document(s)", 9, color=(90, 90, 90))
    pdf.para("Every form is the unchanged official PDF from the office, filled with your answers. Check every "
             "field, then sign by hand. Nothing has been sent to any office.", 10, gap=4)
    for d in docs:
        pdf.para(f"{d.filename}", 9, True, 0.5, color=(30, 60, 140))
        pdf.para(f"{d.title_de} · {d.title_en} ({d.where})", 10, True, 0.5)
        state = (d.error or (f"{d.filled} answers filled" + (f", {d.secure} secure value(s) included"
                                                              if d.secure else "")))
        if d.kind == "link":
            state = "filed online on the official site: your answers to copy are in the text file"
        pdf.para(f"For: {d.office}\nSource: {d.source_url}\nVersion: {d.stand}\nCase: {d.goal}\n{state}", 8.5,
                 gap=3, color=(60, 60, 60))
    if locked:
        pdf.para(f"{locked} more case(s) are protected by an SMS code and are not in this packet. Open them and "
                 "verify by SMS, or log in, then download again.", 9, True, 2, color=(170, 60, 0))
    if any(d.kind == "pdf" and not d.secure and forms.sensitive_keys(d.form_id) for d in docs):
        pdf.para("Tax ID, IBAN and ID numbers are only filled in for cases unlocked by your SMS code (secure "
                 "step). Otherwise write them in by hand.", 8.5, color=(90, 90, 90))
    return bytes(pdf.output())


def bring_pdf(sheets: list[CaseSheet], stamp: str) -> bytes:
    pdf = _Sheet()
    pdf.add_page()
    pdf.para("What to bring · Was Sie mitbringen", 18, True, 2)
    pdf.para(f"Made {stamp}. One block per case: where to go, what to bring, deadlines.", 9, gap=4,
             color=(90, 90, 90))
    for s in sheets:
        pdf.para(s.goal + (f" · {s.city}" if s.city else ""), 13, True, 1)
        how = {"in person": "In person, with an appointment", "post": "By post or online (no appointment)",
               "landlord": "Through your landlord"}.get(s.how, s.how)
        pdf.para(f"Where: {s.office}{' in ' + s.city if s.city and s.how == 'in person' else ''}\nHow: {how}", 10)
        for label, url in s.links:
            pdf.para(f"→ {label}: {url}", 9, color=(30, 60, 140), gap=0.5)
        if s.links:
            pdf.ln(1.5)
        if s.bring:
            pdf.para("Bring / send:", 10, True, 0.5)
            for b in s.bring:
                pdf.para(f"☐ {b}" if pdf.unicode else f"[ ] {b}", 9.5, gap=0.5)
            pdf.ln(1.5)
        due = [i for i in s.steps if i.get("due") or (i.get("due_label") or "now").lower() not in ("now", "next")]
        if due:
            pdf.para("Deadlines:", 10, True, 0.5)
            for i in due:
                pdf.para(f"{i.get('due_label') or i.get('due')}: {i.get('title', '')}", 9.5, gap=0.5)
            pdf.ln(1.5)
        if s.steps:
            pdf.para("Steps:", 10, True, 0.5)
            for k, i in enumerate(s.steps, 1):
                pdf.para(f"{k}. {i.get('title', '')}" + (f" ({i['due_label']})" if i.get("due_label") else ""),
                         9, gap=0.3, color=(60, 60, 60))
        pdf.ln(4)
    return bytes(pdf.output())


def merged_pdf(parts: list[bytes]) -> bytes:
    """One PDF; each document's fields get their own suffix so equal field names never share values."""
    writer = PdfWriter()
    for i, data in enumerate(parts):
        reader = PdfReader(io.BytesIO(data))
        if "/AcroForm" in reader.trailer["/Root"]:
            part = PdfWriter(clone_from=reader)
            filler._rename_fields(part, f"-p{i}")
            buf = io.BytesIO()
            part.write(buf)
            reader = PdfReader(io.BytesIO(buf.getvalue()))
        writer.append(reader)
    writer.set_need_appearances_writer(True)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def build(owned: list[tuple[dict, str]], locked: int, fmt: str = "zip") -> tuple[bytes, list[str]]:
    """(file bytes, names of the files inside). Everything stays in memory."""
    sheets, docs = collect(owned)
    stamp = datetime.now(timezone.utc).strftime("%d.%m.%Y")
    prof, _ = profile.merge([c for c, _ in owned])
    cover = index_pdf(docs, sheets, _person(prof), locked, stamp)
    bring = bring_pdf(sheets, stamp)
    ok = [d for d in docs if d.data and not d.error]
    if fmt == "pdf":
        return merged_pdf([cover, bring, *[d.data for d in ok if d.kind == "pdf"]]), \
            ["00-index.pdf", "01-what-to-bring.pdf", *[d.filename for d in ok if d.kind == "pdf"]]
    buf = io.BytesIO()
    names = ["00-index.pdf", "01-what-to-bring.pdf", *[d.filename for d in ok]]
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("00-index.pdf", cover)
        z.writestr("01-what-to-bring.pdf", bring)
        for d in ok:
            z.writestr(d.filename, d.data)
    return buf.getvalue(), names


@router.post("/packet")
def packet(body: PacketRequest, authorization: str | None = Header(None),
           x_account_session: str | None = Header(None)) -> Response:
    """Download everything: the person's filled official forms + index + what-to-bring, as ZIP or one PDF."""
    if not enabled():
        raise HTTPException(503, "Download everything is turned off right now.")
    username = cases.account_from(authorization, x_account_session)
    owned, locked = profile.owned_cases(body.cases, username)
    if not owned:
        raise HTTPException(401, "verify by SMS code or log in first" if locked else
                            "no proof that any of these cases is yours")
    data, names = build(owned, locked, body.format)
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    ext, media = ("pdf", "application/pdf") if body.format == "pdf" else ("zip", "application/zip")
    log.info("packet built: %d case(s), %d file(s), %s", len(owned), len(names), ext)
    return Response(data, media_type=media, headers={
        "Content-Disposition": f'attachment; filename="BureauCat-documents-{day}.{ext}"',
        "Cache-Control": "no-store", "X-Packet-Files": str(len(names))})

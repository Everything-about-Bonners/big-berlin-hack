"""Build the review preview and the demo PDF from entered fields. Never submits anything."""

from fpdf import FPDF

from app.forms import load_schema
from app.models import PreviewField


def build_fields(form_id: str, entered: dict[str, str], secure_set: set[str]) -> list[PreviewField]:
    out = []
    for f in load_schema(form_id).fields:
        value = (entered.get(f.key) or "").strip() or None
        if f.signature:
            status, value = "signature", "you sign by hand"
        elif f.sensitive:
            status = "secure_link"
            value = "entered on secure page" if f.key in secure_set else "enter via secure link"
        else:
            status = "filled" if value else "missing"
        out.append(PreviewField(key=f.key, label=f.label, label_de=f.label_de, value=value, status=status))
    return out


def missing_required(form_id: str, fields: list[PreviewField]) -> list[str]:
    required = {f.key for f in load_schema(form_id).fields if f.required}
    return [p.key for p in fields if p.status == "missing" and p.key in required]


def _latin1(text: str) -> str:
    # Core PDF fonts are latin-1 only; replace anything else instead of crashing on stage.
    return text.encode("latin-1", "replace").decode("latin-1")


def render_pdf(form_id: str, fields: list[PreviewField]) -> bytes:
    schema = load_schema(form_id)
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 15)
    pdf.cell(0, 10, _latin1(schema.title_de), new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 9)
    pdf.set_text_color(180, 0, 0)
    pdf.cell(0, 6, "DEMO COPY - NOT FOR SUBMISSION. Review, then submit yourself.", new_x="LMARGIN", new_y="NEXT")
    pdf.set_text_color(0, 0, 0)
    pdf.ln(3)
    for p in fields:
        pdf.set_font("Helvetica", "B", 10)
        pdf.cell(70, 7, _latin1(p.label_de))
        pdf.set_font("Helvetica", "", 10)
        pdf.cell(0, 7, _latin1(p.value or "-"), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)
    pdf.set_font("Helvetica", "", 8)
    pdf.cell(0, 5, _latin1(f"Source: {schema.source_url} (as of {schema.as_of})"))
    return bytes(pdf.output())

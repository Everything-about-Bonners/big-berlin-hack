"""Build the review preview and the demo PDF from entered fields. Never submits anything."""

import io
import os

from fpdf import FPDF
from pypdf import PdfReader, PdfWriter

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


def _render_berlin_anmeldung_pdf(fields: list[PreviewField]) -> bytes:
    # Extract values: if sensitive/signature, we use empty string or stars
    vals = {}
    for f in fields:
        if f.status == "filled":
            vals[f.key] = f.value
        elif f.status == "secure_link":
            vals[f.key] = "***"
        else:
            vals[f.key] = ""
            
    pdf_fields = {}
    
    if vals.get("move_in_date"):
        pdf_fields["Neue Wohnung Tag des Einzugs"] = vals["move_in_date"]
        
    street = vals.get("new_street", "")
    addition = vals.get("new_addition", "")
    pdf_fields["Neue Wohnung Straße Hausnummer Zusätze"] = f"{street} {addition}".strip()
    
    postcode = vals.get("new_postcode", "")
    city = vals.get("new_city", "")
    pdf_fields["Neue Wohnung des Einzugs Postleitzahl Gemeinde Ortsteil"] = f"{postcode} {city}".strip()
    
    dtype = vals.get("dwelling_type", "")
    if dtype == "sole residence":
        pdf_fields["Die neue Wohnung ist alleinige Wohnung"] = "/On"
    elif dtype == "main residence":
        pdf_fields["Die neue Wohnung ist Hauptwohnung"] = "/On"
    elif dtype == "secondary residence":
        pdf_fields["Die neue Wohnung ist Nebenwohnung"] = "/On"
        
    p_street = vals.get("prev_street", "")
    pdf_fields["Bisherige Wohnung Straße Hausnummer Zusätze"] = p_street
    
    p_postcode = vals.get("prev_postcode", "")
    p_city = vals.get("prev_city", "")
    pdf_fields["Bisherige Wohnung Postleitzahl Gemeinde Kreis Land"] = f"{p_postcode} {p_city}".strip()
    
    p_kept = vals.get("prev_kept", "")
    if p_kept == "no":
        pdf_fields["Wird die bisherige Wohnung beibehalten? Nein"] = "/On"
    elif p_kept == "yes, as main residence":
        pdf_fields["Wird die bisherige Wohnung beibehalten? Ja und zwar als Hauptwohnung"] = "/On"
    elif p_kept == "yes, as secondary residence":
        pdf_fields["Wird die bisherige Wohnung beibehalten? Ja und zwar als Nebenwohnung"] = "/On"
        
    fname = vals.get("family_name", "")
    doc = vals.get("doctoral_degree", "")
    pdf_fields["Person 1 Familienname ggf Doktorgrad Passname"] = f"{fname} {doc}".strip()
    
    pdf_fields["Person 1 Geburtsname"] = vals.get("birth_name", "")
    pdf_fields["Person 1 Vornamen Rufnamen unterstreichen"] = vals.get("first_names", "")
    
    sex = vals.get("sex", "")
    if sex == "female":
        pdf_fields["Person 1 Geschlecht"] = "W"
    elif sex == "male":
        pdf_fields["Person 1 Geschlecht"] = "M"
    elif sex == "diverse":
        pdf_fields["Person 1 Geschlecht"] = "D"
    elif sex == "not specified":
        pdf_fields["Person 1 Geschlecht"] = "-"
        
    bdate = vals.get("birth_date", "")
    bplace = vals.get("birth_place", "")
    pdf_fields["Person 1 Tag Ort Land der Geburt"] = f"{bdate} {bplace}".strip()
    
    pdf_fields["Person 1 Staatsangehörigkeiten"] = vals.get("citizenship", "")
    
    ms = vals.get("marital_status", "")
    ms_map = {
        "single": "ledig",
        "married": "verheiratet",
        "civil partnership": "Lebenspartnerschaft",
        "divorced": "geschieden",
        "widowed": "verwitwet"
    }
    pdf_fields["Familienstand 1oder 1 und 2Row1"] = ms_map.get(ms, ms)
    
    pdf_fields["Dokument 1 Art"] = vals.get("id_type", "")
    pdf_fields["Dokument 1 Ausstellungsbehörde"] = vals.get("id_authority", "")
    pdf_fields["Dokument 1 Seriennummer"] = vals.get("id_number", "")
    pdf_fields["Dokument 1 Datum"] = vals.get("id_issued", "")
    pdf_fields["Dokumente 1 gültig bis"] = vals.get("id_valid_until", "")
    
    # Remove empty fields
    pdf_fields = {k: v for k, v in pdf_fields.items() if v}
    
    template_path = os.path.join(os.path.dirname(__file__), "berlin_anmeldung_template.pdf")
    reader = PdfReader(template_path)
    writer = PdfWriter()
    writer.append(reader)
    
    if pdf_fields:
        writer.update_page_form_field_values(writer.pages[0], pdf_fields)
        if len(writer.pages) > 1:
            writer.update_page_form_field_values(writer.pages[1], pdf_fields)
            
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def render_pdf(form_id: str, fields: list[PreviewField]) -> bytes:
    if form_id == "berlin-anmeldung":
        return _render_berlin_anmeldung_pdf(fields)
        
    schema = load_schema(form_id)
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 15)
    pdf.cell(0, 10, _latin1(schema.title_de), new_x="LMARGIN", new_y="NEXT", align="C")
    
    pdf.set_font("Helvetica", "B", 12)
    pdf.set_text_color(220, 20, 60)
    pdf.cell(0, 10, "DEMO COPY - NOT FOR SUBMISSION", new_x="LMARGIN", new_y="NEXT", align="C")
    
    pdf.set_text_color(0, 0, 0)
    pdf.ln(5)

    # Group fields by section
    sections = {}
    for f_schema, f_preview in zip(schema.fields, fields, strict=True):
        sections.setdefault(f_schema.section, []).append((f_schema, f_preview))

    section_titles = {
        "new_address": "Neue Wohnung",
        "previous_address": "Bisherige Wohnung",
        "person_1": "Person 1",
        "id_document": "Dokumente",
        "signature": "Unterschrift"
    }

    for section_id, sec_fields in sections.items():
        title = section_titles.get(section_id, section_id)
        
        pdf.set_font("Helvetica", "B", 12)
        pdf.set_fill_color(230, 230, 230)
        pdf.set_text_color(0, 0, 0)
        pdf.cell(0, 8, _latin1(title), border=1, fill=True, new_x="LMARGIN", new_y="NEXT")
        
        for _f_schema, f_preview in sec_fields:
            pdf.set_font("Helvetica", "", 9)
            pdf.set_text_color(0, 0, 0)
            pdf.cell(80, 7, _latin1(f_preview.label_de), border=1)
            
            if f_preview.status == "filled":
                pdf.set_text_color(0, 128, 0)
            elif f_preview.status == "missing":
                pdf.set_text_color(220, 20, 60)
            elif f_preview.status == "secure_link":
                pdf.set_text_color(0, 0, 200)
            elif f_preview.status == "signature":
                pdf.set_text_color(200, 100, 0)
            else:
                pdf.set_text_color(0, 0, 0)
                
            pdf.set_font("Helvetica", "B", 9)
            pdf.cell(0, 7, _latin1(f_preview.value or "-"), border=1, new_x="LMARGIN", new_y="NEXT")
        pdf.ln(4)

    pdf.set_font("Helvetica", "", 8)
    pdf.set_text_color(100, 100, 100)
    pdf.cell(0, 5, _latin1(f"Source: {schema.source_url} (as of {schema.as_of})"), new_x="LMARGIN", new_y="NEXT")
    
    return bytes(pdf.output())

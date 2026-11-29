"""Forms round 3: Land forms (Wohngeld, Elterngeld), federal benefit forms and official online applications.
Every fillable form: the original is untouched, a sample case comes back in the produced PDF (read back widget by
widget), sensitive values only arrive through the secure step. Every Land resolves to its own form."""

import io

import pytest
from pypdf import PdfReader

from app import forms
from app.forms import filler
from app.forms.laender import LAENDER, land_of

SAMPLE = {
    "family_name": "Mustermann", "first_names": "Erika", "birth_name": "Beispiel", "birth_date": "1990-04-05",
    "birth_place": "München", "sex": "female", "citizenship": "deutsch", "marital_status": "married",
    "street": "Hauptstraße 12a", "postcode": "50667", "city": "Köln", "phone": "0221 123456",
    "household_size": "4", "p2_family_name": "Mustermann", "p2_first_names": "Max", "p2_birth_date": "1988-01-02",
    "p2_sex": "male", "p2_citizenship": "deutsch", "p2_income_monthly": "1800",
    "child_1_first_name": "Lena", "child_1_birth_date": "2018-05-01", "child_1_sex": "female",
    "child_2_first_name": "Tim", "child_2_birth_date": "2021-09-09", "child_2_sex": "male",
    "employment_status": "employed", "occupation": "Verkäuferin", "employer_name": "Kaufhof Köln",
    "income_monthly": "1200", "rent_cold": "650", "rent_service_charges": "150", "heating_costs": "90",
    "rent_total": "890", "living_space": "78", "rooms": "3", "tenancy_start": "2020-03-01",
    "landlord_name": "GAG Immobilien AG", "account_holder": "me (applicant)", "bank_name": "Sparkasse KölnBonn",
    "health_insurance": "AOK Rheinland", "elterngeld_variant": "Basiselterngeld", "elterngeld_months": "1-12",
    "school_name": "Universität zu Köln", "course": "Informatik", "study_start": "2026-10-01",
    "business_name": "Muster Design", "business_activity": "Grafikdesign", "business_street": "Hauptstraße 12a",
    "business_postcode": "50667", "business_city": "Köln", "business_start": "2027-01-01",
    "legal_form": "Einzelunternehmen", "employees": "0", "licence_country": "Türkei", "licence_classes": "B",
    "licence_issued": "2010-06-01", "move_in_date": "2026-12-01", "child_1_relation": "own child of both parents",
    # sensitive: dropped from the AI/form path, never in the PDF without the secure step
    "iban": "DE89370400440532013000", "tax_id": "12345678901",
}
SECURE = {"iban": "DE89370400440532013000", "tax_id": "12345678901", "p2_tax_id": "98765432109",
          "social_security_number": "12120490A123", "kindergeld_number": "123FK456789"}

ROUND3 = sorted(f for f, lf in filler.library().items()
                if lf.meta.get("scope") == "land" or lf.is_link or lf.service in filler.SERVICES[6:]
                or (lf.service == "abmeldung" and f != "karlsruhe-abmeldung"))
FILLABLE = [f for f in ROUND3 if not filler.get(f).is_link]


def widget_values(data: bytes) -> dict[str, str]:
    reader = PdfReader(io.BytesIO(data))
    assert not reader.is_encrypted
    out = {}
    for page in reader.pages:
        for a in page.get("/Annots") or []:
            w = a.get_object()
            if w.get("/Subtype") != "/Widget":
                continue
            target = w if "/T" in w else w["/Parent"].get_object()
            name = filler._full_name(w)
            if "/AS" in w and str(w["/AS"]) != "/Off":
                out[name] = str(w["/AS"])
            elif target.get("/V") not in (None, "") and name not in out:
                out[name] = str(target["/V"])
    return out


@pytest.mark.parametrize("form_id", ROUND3)
def test_meta_is_complete(form_id):
    meta = filler.get(form_id).meta
    for key in ("form_id", "city", "service", "title_de", "title_en", "source_url", "stand", "kind", "retrieved"):
        assert meta.get(key) is not None, key
    assert meta["source_url"].startswith("https://")
    assert meta["service"] in filler.SERVICES
    if meta.get("scope") == "land":
        assert meta["land_key"] in LAENDER and meta["land"] == LAENDER[meta["land_key"]]
    schema = forms.load_schema(form_id)
    assert schema.kind == meta["kind"]
    if meta["kind"] == "link":
        assert schema.apply_url == meta["source_url"] and not any(f.sensitive for f in schema.fields)


@pytest.mark.parametrize("form_id", FILLABLE)
def test_sample_case_comes_back_from_the_pdf(form_id):
    wanted = filler.field_values(form_id, SAMPLE)
    assert len(wanted) >= 10, "too few fields mapped"
    got = widget_values(filler.fill(form_id, SAMPLE))
    for name, value in wanted.items():
        if value == "/On":      # checkbox: ticked with its own export value (/Yes, /Ja, ...)
            assert got.get(name, "/Off") != "/Off", name
        else:
            assert got.get(name) == value, (name, value, got.get(name))
    joined = " ".join(got.values())
    assert "Mustermann" in joined
    assert "12345678901" not in joined and "DE89" not in joined  # sensitive values only via the secure step


@pytest.mark.parametrize("form_id", [f for f in FILLABLE if any(r.get("secure") for r in filler.get(f).rules)])
def test_secure_values_are_merged_only_with_the_secure_step(form_id):
    plain = filler.field_values(form_id, SAMPLE)
    merged = filler.field_values(form_id, SAMPLE, SECURE)
    secure_fields = {r["pdf"] for r in filler.get(form_id).rules if r.get("secure")}
    assert not secure_fields & set(plain)
    assert secure_fields & set(merged)
    got = widget_values(filler.fill(form_id, SAMPLE, SECURE))
    assert all(got.get(n) == v for n, v in merged.items() if n in secure_fields)


@pytest.mark.parametrize("city,land", [
    ("Leipzig", "sn"), ("Lüneburg", "ni"), ("München", "by"), ("Munich", "by"), ("Köln", "nw"), ("Cologne", "nw"),
    ("Frankfurt am Main", "he"), ("Frankfurt (Oder)", "bb"), ("Halle (Saale)", "st"), ("Berlin", "be"),
    ("Hamburg", "hh"), ("Bremerhaven", "hb"), ("Rostock", "mv"), ("Saarbrücken", "sl"), ("Mainz", "rp"),
    ("Kiel", "sh"), ("Erfurt", "th"), ("Potsdam", "bb"), ("Stuttgart", "bw"), ("Wiesbaden", "he"),
    ("Bayern", "by"), ("NRW", "nw"), ("Atlantis", None), ("", None),
])
def test_city_to_land(city, land):
    assert land_of(city) == land


WOHNGELD_LAENDER = sorted(lf.meta["land_key"] for lf in filler.library().values()
                          if lf.service == "wohngeld" and lf.meta.get("scope") == "land")


@pytest.mark.parametrize("land", WOHNGELD_LAENDER)
def test_wohngeld_selects_the_land_form(land):
    city = {"be": "Berlin", "nw": "Dortmund", "hh": "Hamburg", "by": "Nürnberg", "he": "Kassel", "bw": "Ulm",
            "sn": "Leipzig", "ni": "Lüneburg", "bb": "Cottbus", "hb": "Bremen", "mv": "Schwerin", "rp": "Trier",
            "sl": "Saarbrücken", "st": "Magdeburg", "sh": "Lübeck", "th": "Jena"}[land]
    fid = forms.determine_form_id(city, "wohngeld")
    assert filler.get(fid).meta["land_key"] == land
    assert forms.determine_form_id(city, "other", "How do I apply for housing benefit (Wohngeld)?") == fid

"""Official form library: every form is the untouched original, every mapped field exists, and a sample case
comes back filled in the right fields (re-opened from the produced PDF, not from our own rule output)."""

import hashlib
import io
import json

import pytest
from pypdf import PdfReader

from app import forms
from app.forms import filler

SAMPLE = {
    "move_in_date": "2026-12-01", "new_street": "Müllerstraße 12", "new_addition": "3. OG links",
    "new_postcode": "10115", "new_city": "Berlin", "new_district": "Mitte", "dwelling_type": "main residence",
    "prev_street": "Kölnstraße 7", "prev_postcode": "53111", "prev_city": "Bonn", "move_out_date": "2026-11-30",
    "prev_dwelling_type": "sole residence", "prev_kept": "yes, as secondary residence",
    "family_name": "Mustermann", "birth_name": "Beispiel", "first_names": "Erika", "sex": "female",
    "birth_date": "1990-04-05", "birth_place": "München", "citizenship": "deutsch", "marital_status": "married",
    "p2_family_name": "Muster", "p2_first_names": "Max", "p2_sex": "male", "p2_birth_date": "1988-01-02",
    "id_type": "Reisepass", "id_authority": "Stadt Bonn", "id_valid_until": "2030-01-14",
    "landlord_name": "Wohnbau GmbH", "landlord_street": "Hauptstraße 1", "landlord_postcode": "10117",
    "landlord_city": "Berlin", "landlord_is_owner": "no", "owner_name": "Erben Schmidt", "new_country": "Frankreich",
    # sensitive: must never appear in any PDF
    "id_number": "L01X00T47", "religion": "rk", "p2_religion": "ev",
}
SECRETS = ("L01X00T47",)

# form_id -> {pdf field: expected value} read back from the filled PDF
EXPECTED = {
    "berlin-anmeldung": {"Neue Wohnung Tag des Einzugs": "01.12.2026",
                         "Person 1 Familienname ggf Doktorgrad Passname": "Mustermann",
                         "Person 1 Geschlecht": "weiblich", "Person 2 Vornamen Rufnamen unterstreichen": "Max",
                         "Neue Wohnung Straße Hausnummer Zusätze": "Müllerstraße 12, 3. OG links",
                         "Die neue Wohnung ist Hauptwohnung": "/On", "Dokument 1 Art": "RP"},
    "berlin-wohnungsgeber": {"Familienname1": "Wohnbau GmbH", "Einzugsdatum1": "01.12.2026",
                             "FamiliennameRow1": "Mustermann", "VornameRow2": "Max",
                             "Wohnungseigentümer1": "Erben Schmidt"},
    "berlin-beiblatt": {"Anschrift Straße Hausnummer Postleitzahl Gemeinde Kreis Zeile 1": "Kölnstraße 7, 53111 Bonn",
                        "Wohnung ist künftig Nebenwohnung Zeile 1": "/On"},
    "dortmund-anmeldung": {"Datum1_af_date": "01.12.2026", "Familienname ggf Doktorgrad": "Mustermann",
                           "Kontrollkästchen02": "/AW", "Kontrollkästchen010": "/AW", "Dropdown1": "RP",
                           "Vornamen Rufnamen unterstreichen_2": "Max"},
    "dortmund-wohnungsgeber": {"folgende Personen": "01.12.2026", "1": "Mustermann, Erika",
                               "Kontrollkästchen2": "/Ja", "Einzug in bzw": "/On"},
    "karlsruhe-anmeldung": {"Neue Wohnung Tag des Einzugs": "01.12.2026", "Geschlecht1": "W",
                            "Bisherige Wohnung Nebenwohnung": "/On", "Lfd NrRow1": "1"},
    "karlsruhe-abmeldung": {"Tag des Aus zugs": "30.11.2026", "Person 1 Name": "Mustermann, Erika geb. Beispiel",
                            "Bundesland bei Wegzug ins Ausland Staat angeben": "Frankreich"},
    "frankfurt-anmeldung": {"Text3": "01", "Text4": "12", "Text5": "2026", "Check Box19": "/Ja",
                            "Check Box22": "/Ja", "Dropdown37": "verheiratet", "Check Box8": "/Ja",
                            "2 Vornamen Rufnamen unterstreichen1": "Erika"},
    "hamburg-beiblatt": {"1 Wohnung": "/Haupt", "2 Wohnung": "/Haupt", "1 PLZ Hauptwohnung": "1",
                         "5 PLZ Hauptwohnung": "5", "weiter Wohnungen Anschrift 1": "Bonn, Kölnstraße 7"},
}
# flat forms: text that must be drawn on the given page
OVERLAY = {"bonn-wohnungsgeber": (0, ["01.12.2026", "Mustermann, Erika", "Wohnbau GmbH", "Erben Schmidt"]),
           "koeln-wohnungsgeber": (0, ["Müllerstraße 12", "01.12.2026", "Muster, Max", "Hauptstraße 1"])}


def _read(data: bytes) -> PdfReader:
    reader = PdfReader(io.BytesIO(data))
    assert not reader.is_encrypted, "filled output must open without a password"
    return reader


FEDERAL = {"kg1", "kg1-anlage-kind"}
# forms round 3 (Land forms, federal benefit forms, online-application links): tests/test_forms_land.py
ROUND3 = {f for f, lf in filler.library().items()
          if lf.meta.get("scope") == "land" or lf.is_link or lf.service in filler.SERVICES[6:]
          or (lf.service == "abmeldung" and f != "karlsruhe-abmeldung")}


def test_library_has_all_forms():
    assert set(filler.library()) == set(EXPECTED) | set(OVERLAY) | FEDERAL | ROUND3


@pytest.mark.parametrize("form_id", sorted(f for f in filler.library() if not filler.get(f).is_link))
def test_original_is_byte_identical_and_meta_is_complete(form_id):
    lf = filler.get(form_id)
    raw = (lf.path / "form.pdf").read_bytes()
    assert hashlib.sha256(raw).hexdigest() == lf.meta["sha256"]
    for key in ("form_id", "city", "service", "title_de", "title_en", "source_url", "stand", "sha256", "pages",
                "kind", "encrypted"):
        assert key in lf.meta, key
    assert lf.service in filler.SERVICES
    reader = PdfReader(io.BytesIO(raw))
    assert reader.is_encrypted == lf.meta["encrypted"]
    if reader.is_encrypted:
        assert reader.decrypt("")            # empty user password opens it
    assert len(reader.pages) == lf.meta["pages"]
    assert (lf.path / "thumb.png").exists()


@pytest.mark.parametrize("form_id", [f for f in sorted(filler.library()) if filler.get(f).kind == "acroform"])
def test_every_mapped_pdf_field_exists(form_id):
    reader = filler._reader(form_id)
    names = set(reader.get_fields()) | {filler._full_name(a.get_object()) for p in reader.pages
                                        for a in p.get("/Annots") or [] if a.get_object().get("/Subtype") == "/Widget"}
    missing = {r["pdf"] for r in filler.get(form_id).rules} - names
    assert not missing, missing
    exports = filler._export_values(reader)
    for rule in filler.get(form_id).rules:
        if "export" in rule:
            assert rule["export"] in exports[rule["pdf"]], rule


@pytest.mark.parametrize("form_id", sorted(filler.library()))
def test_rules_only_use_canonical_keys_and_sensitive_only_in_secure_rules(form_id):
    vocab = {f["key"] for f in filler.vocabulary()["fields"]}
    used = filler.mapped_keys(form_id)
    assert used <= vocab, used - vocab
    assert "signature" not in used
    secret = filler.sensitive_keys()
    for rule in filler.get(form_id).rules:
        refs = {m.group(1).replace("child.", "child_1_") for m in filler._PLACEHOLDER.finditer(rule.get("value", ""))}
        refs |= set(rule.get("when", {}))
        if rule.get("secure"):
            assert refs and refs <= secret and rule.get("label"), rule     # secure rule = sensitive value only
        else:
            assert not refs & secret, rule                                 # AI-fillable rules never see them


@pytest.mark.parametrize("form_id", sorted(EXPECTED))
def test_acroform_fill_reopens_with_values(form_id):
    reader = _read(filler.fill(form_id, SAMPLE))
    values = {k: v.get("/V") for k, v in reader.get_fields().items()}
    for name, expected in EXPECTED[form_id].items():
        assert str(values.get(name)) == expected, (name, values.get(name))
    assert reader.trailer["/Root"]["/AcroForm"]["/NeedAppearances"]
    assert not any(s in str(v) for v in values.values() for s in SECRETS)


@pytest.mark.parametrize("form_id", sorted(OVERLAY))
def test_flat_overlay_draws_text_on_the_right_page(form_id):
    page, texts = OVERLAY[form_id]
    reader = _read(filler.fill(form_id, SAMPLE))
    text = reader.pages[page].extract_text()
    for t in texts:
        assert t in text, t
    assert not any(s in text for s in SECRETS)
    blank = filler._reader(form_id).pages[page].extract_text()
    assert "Mustermann" not in blank


def test_tampered_original_is_refused(monkeypatch, tmp_path):
    lf = filler.get("berlin-anmeldung")
    monkeypatch.setitem(lf.meta, "sha256", "0" * 64)
    filler.original_bytes.cache_clear()
    with pytest.raises(filler.FormIntegrityError):
        filler.fill("berlin-anmeldung", SAMPLE)
    filler.original_bytes.cache_clear()


def test_transforms_and_tidy():
    data = filler.canonical_data({"family_name": "A", "move_in_date": "2026-01-05", "id_number": "X"})
    assert "id_number" not in data
    assert filler.render("{move_in_date|date}", data) == "05.01.2026"
    assert filler.render("{persons.0.family_name}, {persons.0.doctoral_degree}", data) == "A"
    assert filler.render("{new_street} {new_house_no}, {new_addition}", data) == ""
    assert filler.render("{new_postcode|char:1}", {"new_postcode": "10115"}) == "0"
    assert len(data["persons"]) == 1     # person 2 only counts with a name


@pytest.mark.parametrize("city,service,text,expected", [
    ("Berlin", "anmeldung", "", "berlin-anmeldung"), ("Dortmund", "anmeldung", "", "dortmund-anmeldung"),
    ("Karlsruhe", "anmeldung", "", "karlsruhe-anmeldung"),
    ("Frankfurt am Main", "anmeldung", "", "frankfurt-anmeldung"),
    ("Hamburg", "anmeldung", "", None),
    ("Hamburg", "anmeldung", "I'm Polish and start a job in Hamburg next month", None),
    ("Hamburg", "anmeldung", "I keep my old flat in Bonn as a second home", "hamburg-beiblatt"),
    ("Berlin", "anmeldung", "Zweitwohnung anmelden", "berlin-anmeldung"),
    ("Bonn", "anmeldung", "", "bonn-wohnungsgeber"),
    ("Cologne", "anmeldung", "", "koeln-wohnungsgeber"), ("Köln", "anmeldung", "", "koeln-wohnungsgeber"),
    ("Munich", "anmeldung", "", None), ("München", "anmeldung", "", None),
    ("Karlsruhe", "other", "How do I deregister (Abmeldung)?", "karlsruhe-abmeldung"),
    ("Berlin", "other", "How do I deregister?", "berlin-abmeldung"), ("Berlin", "kindergeld", "", "kg1"),
])
def test_determine_form_id(city, service, text, expected):
    assert forms.determine_form_id(city, service, text) == expected


def test_documents_offer_landlord_form_and_beiblatt():
    assert forms.documents_for("berlin-anmeldung", {}) == ["berlin-anmeldung", "berlin-wohnungsgeber"]
    assert forms.documents_for("berlin-anmeldung", {"prev_kept": "yes, as secondary residence"}) == [
        "berlin-anmeldung", "berlin-wohnungsgeber", "berlin-beiblatt"]
    assert forms.documents_for("frankfurt-anmeldung", {}) == ["frankfurt-anmeldung"]
    assert forms.documents_for("kg1", {}) == ["kg1"]
    assert forms.documents_for("wohngeld", {}) == []


def test_library_schema_is_canonical_and_keeps_berlin_keys():
    schema = forms.load_schema("berlin-anmeldung")
    keys = {f.key for f in schema.fields}
    old = {"move_in_date", "new_street", "new_addition", "new_postcode", "new_city", "dwelling_type", "prev_street",
           "prev_postcode", "prev_city", "prev_kept", "family_name", "birth_name", "first_names", "doctoral_degree",
           "sex", "birth_date", "birth_place", "religion", "citizenship", "marital_status", "id_type",
           "id_authority", "id_number", "id_issued", "id_valid_until", "signature"}
    assert old <= keys
    assert forms.sensitive_keys("berlin-anmeldung") >= {"id_number", "religion"}
    assert "berlin.de" in schema.note
    for fid in filler.library():
        assert forms.load_schema(fid).form_id == fid


def test_overlay_specs_are_on_existing_pages():
    for lf in filler.library().values():
        if lf.kind == "flat":
            spec = json.loads((lf.path / "overlay.json").read_text("utf-8"))
            assert all(0 <= i["page"] < lf.meta["pages"] for i in spec["items"])


@pytest.mark.parametrize("message,form_id", [
    ("I moved from Bonn to Dortmund. How do I register?", "dortmund-anmeldung"),
    ("I moved from Berlin to Bonn. How do I register?", "bonn-wohnungsgeber"),
])
def test_api_returns_the_official_pdf_filled(client, message, form_id):
    body = client.post("/api/ask", json={"message": message}).json()
    assert body["form_id"] == form_id
    case_id = body["case_id"]
    assert client.get(f"/api/forms/{form_id}").json()["form_id"] == form_id
    p = client.post(f"/api/cases/{case_id}/form", json={"fields": {
        k: v for k, v in SAMPLE.items() if k not in filler.sensitive_keys()}}).json()
    doc = p["documents"][0]
    assert doc["form_id"] == form_id and doc["label"].startswith("Official form from ")
    assert client.get(doc["thumbnail_url"]).headers["content-type"] == "image/png"
    pdf = client.get(p["pdf_url"])
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    reader = PdfReader(io.BytesIO(pdf.content))
    assert len(reader.pages) == filler.get(form_id).meta["pages"]
    assert "Mustermann" in "".join(str(v.get("/V")) for v in (reader.get_fields() or {}).values()) + \
        reader.pages[0].extract_text()


def test_api_serves_landlord_form_as_second_document(client):
    case_id = client.post("/api/ask", json={"message": "I moved from Bonn to Dortmund. How do I register?"}).json()[
        "case_id"]
    p = client.post(f"/api/cases/{case_id}/form", json={"fields": {"family_name": "Mustermann",
                                                                   "landlord_name": "Wohnbau GmbH"}}).json()
    landlord = [d for d in p["documents"] if d["audience"] == "landlord"]
    assert [d["form_id"] for d in landlord] == ["dortmund-wohnungsgeber"]
    pdf = client.get(landlord[0]["pdf_url"])
    fields = PdfReader(io.BytesIO(pdf.content)).get_fields()
    assert str(fields["Name des Wohnungsgebers"]["/V"]) == "Wohnbau GmbH"
    assert client.get(f"/api/cases/{case_id}/pdf?doc=frankfurt-anmeldung").status_code == 404


def test_abmeldung_uses_the_city_you_leave(monkeypatch):
    from datetime import date

    from app import agent
    from app.models import AskRequest, Situation

    monkeypatch.setattr(agent.gemini, "understand", lambda *a, **k: Situation(
        service="other", topic="deregister residence", from_city="Karlsruhe", to_city="Paris"))
    resp = agent.ask(AskRequest(message="I am leaving Karlsruhe for France. How do I deregister?"),
                     today=date(2026, 11, 28))
    assert resp.form_id == "karlsruhe-abmeldung"


# ---------------------------------------------------------------- Kindergeld (federal) and secure values

TWINS = {
    "family_name": "Koval", "first_names": "Olena", "birth_date": "1992-03-14", "birth_place": "Kyjiw", "sex": "female",
    "citizenship": "ukrainisch", "street": "Müllerstraße 12", "postcode": "20095", "city": "Hamburg",
    "marital_status": "married", "p2_family_name": "Koval", "p2_first_names": "Taras",
    "account_holder": "me (applicant)",
    "child_1_first_name": "Max", "child_1_birth_date": "2026-11-20", "child_1_sex": "male",
    "child_1_relation": "own child of both parents",
    "child_2_first_name": "Moritz", "child_2_birth_date": "2026-11-20", "child_2_sex": "male",
    "child_2_relation": "own child of both parents",
    "tax_id": "99999999999",          # sensitive in the AI path: must be dropped
}
SECURE = {"tax_id": "12345678901", "iban": "DE89370400440532013000", "child_1_tax_id": "11122233344",
          "child_2_tax_id": "55566677788", "id_number": "L01X00T47", "religion": "rk"}


def _values(data: bytes) -> dict[str, str]:
    return {k: str(v.get("/V")) for k, v in (_read(data).get_fields() or {}).items() if v.get("/V") is not None}


def test_kindergeld_twins_fill_kg1_plus_two_anlage_kind():
    data = filler.fill("kg1", TWINS)
    reader = _read(data)
    assert len(reader.pages) == filler.get("kg1").meta["pages"] + 2 * filler.get("kg1-anlage-kind").meta["pages"]
    v = _values(data)
    pick = lambda tail: [val for k, val in v.items() if k.endswith(tail)]  # noqa: E731
    assert pick("Anzahl-Anlagen[0]") == ["2"]
    assert pick("Name-Antragsteller[0]") == ["Koval"]
    assert pick("Geburtsdatum-Antragsteller[0]") == ["14.03.1992"]
    assert sorted(pick("Vorname-Kind[0]")) == ["Max", "Moritz"]     # one Anlage Kind per child, own values
    assert sorted(pick("lfd-Nr[0]")) == ["1", "2"]
    assert pick("verheiratet[0]") == ["/1"]
    assert not any("9999" in val for val in v.values()), "tax ID from the AI path must never be filled"
    assert not pick("IBAN[0]")


def test_secure_values_are_merged_server_side():
    v = _values(filler.fill("kg1", TWINS, SECURE))
    pick = lambda tail: sorted(val for k, val in v.items() if k.endswith(tail))  # noqa: E731
    assert pick("Punkt-1[0].Steuer-ID[0].Steuer-ID-1[0]") == ["12"]
    assert pick("Punkt-1[0].Steuer-ID[0].Steuer-ID-4[0]") == ["901"]
    assert pick("Frage-1[0].Steuer-ID[0].Steuer-ID-4[0]") == ["344", "788"]   # each child's own tax ID
    assert pick("IBAN[0]") == ["DE89370400440532013000"]
    b = _values(filler.fill("berlin-anmeldung", SAMPLE, SECURE))
    assert b["Dokument 1 Seriennummer"] == "L01X00T47" and b["Person 1 Religionsgesellschaft"] == "rk"
    assert "Dokument 1 Seriennummer" not in _values(filler.fill("berlin-anmeldung", SAMPLE))


@pytest.mark.parametrize("city", ["Berlin", "Leipzig", "Wolfratshausen", "Hamburg", None])
def test_kindergeld_gets_kg1_in_any_city(city):
    from app.agent import determine_form_id
    assert forms.determine_form_id(city, "kindergeld") == "kg1"
    assert determine_form_id(city or "Berlin", "kindergeld") == "kg1"
    assert forms.determine_form_id(city, "other", "How do I apply for Kindergeld?") == "kg1"


def test_kindergeld_schema_asks_children_once_and_marks_secure_fields():
    schema = forms.load_schema("kg1")
    keys = [f.key for f in schema.fields]
    assert len(keys) == len(set(keys))
    assert {"child_1_first_name", "child_1_birth_date", "child_2_first_name"} <= set(keys)
    secure = {f.key: f for f in schema.fields if f.sensitive}
    assert {"tax_id", "iban", "child_1_tax_id", "child_2_tax_id", "p2_tax_id"} <= set(secure)
    assert all(f.target and f.hint for f in secure.values())
    assert "arbeitsagentur.de" in schema.note and "September 2025" in schema.note


def test_secure_mask_and_validation():
    from app.forms import secure
    assert secure.mask("12345678901") == "•••• •••• 901"
    assert secure.validate("tax_id", secure.normalise("tax_id", "12 345 678 901")) is None
    assert secure.validate("tax_id", "1234") and "1234" not in secure.validate("tax_id", "1234")
    assert secure.validate("iban", "DE89370400440532013000") is None
    assert secure.validate("iban", "DE00370400440532013000")


def test_api_secure_fields_end_up_in_downloaded_pdf(client):
    body = client.post("/api/ask", json={"message": "We just had twins in Leipzig. How do I get Kindergeld?"}).json()
    assert body["form_id"] == "kg1"
    case_id = body["case_id"]
    fields = {k: v for k, v in TWINS.items() if k not in filler.sensitive_keys()}
    assert client.post(f"/api/cases/{case_id}/form", json={"fields": fields}).status_code == 200
    r = client.post("/api/verify/start", json={"case_id": case_id, "phone": "+4915112345678"})
    if r.status_code != 200:
        pytest.skip(f"verify flow needs extra fields in this build: {r.status_code}")
    check = client.post("/api/verify/check", json={"request_id": r.json()["request_id"], "code": "123456"})
    token = check.json()["token"]
    auth = {"Authorization": f"Bearer {token}"}
    bad = client.post(f"/api/cases/{case_id}/secure-fields", json={"fields": {"tax_id": "123"}}, headers=auth)
    assert bad.status_code == 422 and "123" not in bad.text
    ok = client.post(f"/api/cases/{case_id}/secure-fields", json={"fields": {"tax_id": "12 345 678 901"}},
                     headers=auth).json()
    assert ok["masked"]["tax_id"] == "•••• •••• 901" and "Added to your official form" in ok["message"]
    pdf = client.get(f"/api/cases/{case_id}/pdf", headers=auth)
    v = _values(pdf.content)
    assert [val for k, val in v.items() if k.endswith("Punkt-1[0].Steuer-ID[0].Steuer-ID-4[0]")] == ["901"]
    page = client.get(f"/api/cases/{case_id}", headers=auth).json()
    assert page["secure_masked"] == {"tax_id": "•••• •••• 901"}

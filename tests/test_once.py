""""Tell it once": profile merge precedence, prefill across cases, the packet (contents, values, sheet) and its auth."""

import io
import json
import zipfile

import pytest
from pypdf import PdfReader

from app import live_config, profile
from tests.test_cases import acct, bearer, register
from tests.test_cases_ui import node, run

ANMELDUNG = "I moved from Bonn to Berlin. How do I register?"
KINDERGELD = "We just had a baby in Berlin and want to apply for Kindergeld."
PERSON = {"family_name": "Muster", "first_names": "Mia", "birth_date": "1990-01-02", "birth_place": "Bonn",
          "citizenship": "deutsch", "new_street": "Hauptstr. 5", "new_postcode": "10115", "new_city": "Berlin",
          "move_in_date": "2026-11-20", "landlord_name": "Wohnbau GmbH"}


def ask(client, message):
    body = client.post("/api/ask", json={"message": message}).json()
    return body["case_id"], body["owner_token"], body["form_id"]


def ref(case_id, token):
    return {"case_id": case_id, "token": token}


def values(data: bytes) -> dict[str, str]:
    return {k: str(v.get("/V")) for k, v in (PdfReader(io.BytesIO(data)).get_fields() or {}).items()
            if v.get("/V") is not None}


def text(data: bytes) -> str:
    return "\n".join(p.extract_text() for p in PdfReader(io.BytesIO(data)).pages)


@pytest.fixture
def flags(tmp_path, monkeypatch):
    f = tmp_path / "live.json"
    monkeypatch.setenv("APP_SETTINGS_PATH", str(f))

    def write(data):
        f.write_text(json.dumps(data))
        live_config.reset_cache()

    yield write
    live_config.reset_cache()


@pytest.fixture
def two_cases(client):
    """An Anmeldung case with the person's answers + a fresh Kindergeld case, both on this device."""
    a, ta, fa = ask(client, ANMELDUNG)
    k, tk, fk = ask(client, KINDERGELD)
    assert (fa, fk) == ("berlin-anmeldung", "kg1")
    assert client.post(f"/api/cases/{a}/form", json={"fields": PERSON}).status_code == 200
    return (a, ta), (k, tk)


# ---------------------------------------------------------------- merge precedence

def test_merge_precedence_newest_form_wins_and_derives_the_current_address():
    old = {"case_id": "old", "form_at": "2026-11-01T00:00:00+00:00",
           "form": {"family_name": "Alt", "first_names": "Mia", "new_street": "Hauptstr.", "new_house_no": "5",
                    "new_postcode": "10115", "new_city": "Berlin", "move_in_date": "2026-11-20",
                    "signature": "x", "tax_id": "12345678901"}}
    new = {"case_id": "new", "form_at": "2026-11-02T00:00:00+00:00", "form": {"family_name": "Neu", "city": "Bonn"}}
    vals, src = profile.merge([new, old])
    assert vals["family_name"] == "Neu" and src["family_name"] == "new"      # newest form save wins
    assert vals["first_names"] == "Mia" and src["first_names"] == "old"      # older cases fill the gaps
    assert vals["street"] == "Hauptstr. 5" and vals["postcode"] == "10115"  # derived: new address = current address
    assert vals["city"] == "Bonn"                                            # a real value beats a derived one
    assert vals["tenancy_start"] == "2026-11-20" and src["street"] == "derived"
    assert "signature" not in vals and "tax_id" not in vals                  # never signatures or sensitive values
    assert profile.merge([new, old], exclude="new")[0]["family_name"] == "Alt"


def test_prefill_never_overwrites_the_cases_own_answer():
    add = profile.prefill("kg1", {"family_name": "Own"}, {"family_name": "Other", "first_names": "Mia",
                                                          "sex": "not-an-option", "tax_id": "12345678901"})
    assert add == {"first_names": "Mia"}   # own value kept; invalid select option and sensitive keys never copied


# ---------------------------------------------------------------- prefill across two cases (API)

def test_second_case_prefills_from_the_first(client, two_cases):
    (a, ta), (k, tk) = two_cases
    r = client.post("/api/profile", json={"cases": [ref(a, ta), ref(k, tk)], "case_id": k}).json()
    assert r["enabled"] and r["form_id"] == "kg1"
    assert r["values"]["family_name"] == "Muster" and r["values"]["first_names"] == "Mia"
    assert r["values"]["street"] == "Hauptstr. 5" and r["values"]["postcode"] == "10115"
    assert "move_in_date" not in r["values"]          # only fields of the Kindergeld form
    assert [c["case_id"] for c in r["from_cases"]] == [a]
    assert "child_1_first_name" in r["missing"] and "family_name" not in r["missing"]
    # the Kindergeld answers go back into the profile for the Anmeldung case (both directions)
    client.post(f"/api/cases/{k}/form", json={"fields": {"marital_status": r["values"].get("marital_status") or "",
                                                         "doctoral_degree": "Dr."}})
    back = client.post("/api/profile", json={"cases": [ref(a, ta), ref(k, tk)], "case_id": a}).json()
    assert back["values"].get("doctoral_degree") == "Dr."


def test_profile_needs_proof(client, two_cases):
    (a, ta), (k, tk) = two_cases
    assert client.post("/api/profile", json={"cases": []}).status_code == 401
    assert client.post("/api/profile", json={"cases": [ref(a, tk)]}).status_code == 401          # wrong token
    assert client.post("/api/profile", json={"cases": [ref(k, tk)], "case_id": a}).status_code == 403
    only_k = client.post("/api/profile", json={"cases": [ref(k, tk)], "case_id": k}).json()
    assert only_k["values"] == {}                                    # A's data never leaks without A's token


# ---------------------------------------------------------------- packet

def test_packet_has_both_filled_forms_index_and_sheet(client, two_cases):
    (a, ta), (k, tk) = two_cases
    r = client.post("/api/packet", json={"cases": [ref(a, ta), ref(k, tk)]})
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    assert r.headers["cache-control"] == "no-store" and "attachment" in r.headers["content-disposition"]
    z = zipfile.ZipFile(io.BytesIO(r.content))
    names = z.namelist()
    assert names[:2] == ["00-index.pdf", "01-what-to-bring.pdf"]
    anm = next(n for n in names if "Anmeldung" in n)
    landlord = next(n for n in names if "Wohnungsgeber" in n)
    kg = next(n for n in names if "Kindergeld" in n)
    av = values(z.read(anm))
    assert "Muster" in av.values() and "20.11.2026" in av.values()
    assert "Wohnbau GmbH" in values(z.read(landlord)).values()
    kv = values(z.read(kg))
    pick = lambda tail: [v for key, v in kv.items() if key.endswith(tail)]  # noqa: E731
    assert pick("Name-Antragsteller[0]") == ["Muster"]                       # told once, in the Anmeldung case
    assert pick("Anschrift-Antragsteller[0]") == ["Hauptstr. 5, 10115 Berlin"]
    index = text(z.read("00-index.pdf"))
    assert "Anmeldung bei der Meldebehörde" in index and "Antrag auf Kindergeld (KG 1)" in index
    assert "arbeitsagentur.de" in index and "01.25" in index
    sheet = text(z.read("01-what-to-bring.pdf"))
    assert "What to bring" in sheet and "Bürgeramt" in sheet and "Familienkasse" in sheet
    assert "service.berlin.de/terminvereinbarung" in sheet                   # booking link
    assert "signed by hand" in sheet and "Copies only" in sheet              # originals vs copies


def test_packet_as_one_pdf_keeps_every_documents_values(client, two_cases):
    (a, ta), (k, tk) = two_cases
    r = client.post("/api/packet", json={"cases": [ref(a, ta), ref(k, tk)], "format": "pdf"})
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
    v = values(r.content)
    assert sum(1 for x in v.values() if x == "Muster") >= 3                  # Anmeldung, landlord, KG 1
    assert len(PdfReader(io.BytesIO(r.content)).pages) >= 2 + 1 + 1 + 5


def test_packet_auth(client, two_cases):
    (a, ta), (k, tk) = two_cases
    assert client.post("/api/packet", json={"cases": []}).status_code == 401
    assert client.post("/api/packet", json={"cases": [ref(a, tk), ref(k, ta)]}).status_code == 401
    # only K's token: the packet contains K only, never A's forms
    z = zipfile.ZipFile(io.BytesIO(client.post("/api/packet", json={"cases": [ref(k, tk), ref(a, "x" * 20)]}).content))
    assert not any("Anmeldung" in n for n in z.namelist())
    assert "Muster" not in values(z.read(next(n for n in z.namelist() if "Kindergeld" in n))).values()


def test_packet_merges_secure_values_only_with_sms_proof(client, two_cases):
    (a, ta), (k, tk) = two_cases
    session = register(client, k, username="once_mia", phone="+4915100000091")
    r = client.post("/api/verify/start", json={"case_id": k, "phone": "+4915100000091"}).json()
    sms = client.post("/api/verify/check", json={"request_id": r["request_id"], "code": "123456"}).json()["token"]
    assert client.post(f"/api/cases/{k}/secure-fields", json={"fields": {"tax_id": "12345678901"}},
                       headers=bearer(sms)).status_code == 200

    def kg(**kw):
        resp = client.post("/api/packet", **kw)
        assert resp.status_code == 200, resp.text
        z = zipfile.ZipFile(io.BytesIO(resp.content))
        v = values(z.read(next(n for n in z.namelist() if "Kindergeld" in n)))
        return [x for key, x in v.items() if key.endswith("Punkt-1[0].Steuer-ID[0].Steuer-ID-4[0]")], z

    assert kg(json={"cases": [ref(a, ta), ref(k, sms)]})[0] == ["901"]          # SMS token: tax ID in the PDF
    assert kg(json={"cases": [ref(a, ta)]}, headers=acct(session))[0] == ["901"]   # owning account: same
    # phone-bound case with only the owner token: left out and counted, never filled
    locked = client.post("/api/packet", json={"cases": [ref(k, tk)]})
    assert locked.status_code == 401
    _, z = kg(json={"cases": [ref(a, ta), ref(k, sms)]})
    assert "12345678901" not in text(z.read("00-index.pdf"))


def test_kill_switch(client, two_cases, flags):
    (a, ta), (k, tk) = two_cases
    flags({"flags": {"tell_it_once": False}})
    assert client.get("/api/config").json()["flags"]["tell_it_once"] is False
    assert client.post("/api/profile", json={"cases": [ref(a, ta)], "case_id": a}).json() == {
        "enabled": False, "values": {}, "missing": [], "from_cases": []}
    assert client.post("/api/packet", json={"cases": [ref(a, ta)]}).status_code == 503


# ---------------------------------------------------------------- web/cases.js helpers

@node
def test_packet_refs_prefill_and_filename_helpers():
    r = run("""
      const l = [{id: 'a', ownerToken: 'oa'}, {id: 'b', ownerToken: 'ob', smsToken: 'sb'}, {id: 'c'}];
      return [C.packetRefs(l, {id: 'a', token: 'sa'}), C.packetRefs(l),
              C.applyPrefill({family_name: 'Own', city: ''}, {family_name: 'X', city: 'Berlin', first_names: 'Mia'}),
              C.filenameFrom('attachment; filename="BureauCat-documents-2026-11-29.zip"', 'f'),
              C.filenameFrom('attachment; filename="../x y"', 'fallback.zip')];
    """)
    assert r[0] == [{"case_id": "a", "token": "sa"}, {"case_id": "b", "token": "sb"}]   # tab's SMS token wins
    assert r[1] == [{"case_id": "a", "token": "oa"}, {"case_id": "b", "token": "sb"}]
    assert r[2] == {"values": {"family_name": "Own", "city": "Berlin", "first_names": "Mia"},
                    "added": ["city", "first_names"]}
    assert r[3] == "BureauCat-documents-2026-11-29.zip" and r[4] == "fallback.zip"

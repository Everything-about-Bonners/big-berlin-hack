from app.integrations import vonage


def test_kg1_twins_arrived(client):
    res = client.post("/api/ask", json={"message": "We just had twins arrived, how to get support?"})
    assert res.status_code == 200
    body = res.json()
    assert body["form_id"] == "kg1"

    case_id = body["case_id"]

    schema = client.get("/api/forms/kg1").json()
    assert any(f["key"] == "tax_id" and f["sensitive"] for f in schema["fields"])

    bad = client.post(f"/api/cases/{case_id}/form", json={"fields": {"tax_id": "12345"}})
    assert bad.status_code == 422

    req = client.post("/api/verify/start", json={"case_id": case_id, "phone": "+49000000000"}).json()
    ok = client.post("/api/verify/check", json={"request_id": req["request_id"], "code": vonage.STUB_CODE}).json()
    auth = {"Authorization": f"Bearer {ok['token']}"}

    ok_secure = client.post(f"/api/cases/{case_id}/secure-fields", json={"fields": {"tax_id": "12345678901"}},
                            headers=auth)
    assert ok_secure.status_code == 200
    assert ok_secure.json()["masked"]["tax_id"] == "•••• •••• 901"

    page = client.get(f"/api/cases/{case_id}", headers=auth).json()
    assert "tax_id" in page["secure_fields_set"]


def test_wohngeld_rent_went_up(client):
    res = client.post("/api/ask", json={"message": "My rent went up, how to get Wohngeld?"})
    assert res.status_code == 200
    body = res.json()
    assert body["form_id"] == "wohngeld-be"      # official Berlin form (the city is assumed to be Berlin)

    case_id = body["case_id"]

    schema = client.get("/api/forms/wohngeld-be").json()
    assert any(f["key"] == "iban" and f["sensitive"] for f in schema["fields"])

    bad = client.post(f"/api/cases/{case_id}/form", json={"fields": {"iban": "DE123"}})
    assert bad.status_code == 422

    req = client.post("/api/verify/start", json={"case_id": case_id, "phone": "+49000000001"}).json()
    ok = client.post("/api/verify/check", json={"request_id": req["request_id"], "code": vonage.STUB_CODE}).json()
    auth = {"Authorization": f"Bearer {ok['token']}"}

    ok_secure = client.post(
        f"/api/cases/{case_id}/secure-fields",
        json={"fields": {"iban": "DE89 3704 0044 0532 0130 00"}},
        headers=auth,
    )
    assert ok_secure.status_code == 200

    page = client.get(f"/api/cases/{case_id}", headers=auth).json()
    assert "iban" in page["secure_fields_set"]

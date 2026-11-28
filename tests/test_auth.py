def test_auth_protection(client):
    case_id = client.post("/api/ask", json={"message": "I moved to Berlin"}).json()["case_id"]

    # Before verify, /form and /pdf work
    r = client.post(f"/api/cases/{case_id}/form", json={"fields": {"family_name": "Test"}})
    assert r.status_code == 200
    r = client.get(f"/api/cases/{case_id}/pdf")
    assert r.status_code == 200

    # Start verify, binding the phone to the case
    client.post("/api/verify/start", json={"case_id": case_id, "username": "testuser",
                                          "password": "password123", "phone": "+49000000000"})

    # Now /form and /pdf need auth
    r = client.post(f"/api/cases/{case_id}/form", json={"fields": {"family_name": "Test2"}})
    assert r.status_code == 401

    r = client.get(f"/api/cases/{case_id}/pdf")
    assert r.status_code == 401

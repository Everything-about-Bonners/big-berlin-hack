from app import auth
from app.integrations import clickhouse, vonage


def test_auth_protection(client):
    case_id = client.post("/api/ask", json={"message": "I moved to Berlin"}).json()["case_id"]

    # Before verify, /form and /pdf work
    r = client.post(f"/api/cases/{case_id}/form", json={"fields": {"family_name": "Test"}})
    assert r.status_code == 200
    r = client.get(f"/api/cases/{case_id}/pdf")
    assert r.status_code == 200

    # Start verify, binding the phone to the case (backwards-compatible contract without credentials)
    r = client.post("/api/verify/start", json={"case_id": case_id, "phone": "+49000000000"})
    assert r.status_code == 200

    # Now /form and /pdf need auth
    r = client.post(f"/api/cases/{case_id}/form", json={"fields": {"family_name": "Test2"}})
    assert r.status_code == 401

    r = client.get(f"/api/cases/{case_id}/pdf")
    assert r.status_code == 401


def test_account_registration_prevents_squatting(client):
    case_id = client.post("/api/ask", json={"message": "I moved to Berlin"}).json()["case_id"]

    # Register start: credentials are provided but account must NOT be committed yet
    res = client.post("/api/verify/start", json={
        "case_id": case_id,
        "username": "bob_unverified",
        "password": "mypassword123",
        "phone": "+4915100000002"
    })
    assert res.status_code == 200
    req_id = res.json()["request_id"]

    # Account must NOT exist in ClickHouse before verification
    assert clickhouse.get_account("bob_unverified") is None

    # Failed verification (wrong code) must NOT commit the account
    check_bad = client.post("/api/verify/check", json={"request_id": req_id, "code": "000000"}).json()
    assert check_bad["verified"] is False
    assert clickhouse.get_account("bob_unverified") is None

    # Successful verification commits the account
    check_ok = client.post("/api/verify/check", json={"request_id": req_id, "code": vonage.STUB_CODE}).json()
    assert check_ok["verified"] is True
    assert check_ok["token"]

    account = clickhouse.get_account("bob_unverified")
    assert account is not None
    assert account["username"] == "bob_unverified"
    assert account["phone"] == "+4915100000002"
    assert auth.verify_password("mypassword123", account["password_hash"])


def test_account_login_existing_user(client):
    case1 = client.post("/api/ask", json={"message": "I moved to Berlin"}).json()["case_id"]
    res1 = client.post("/api/verify/start", json={
        "case_id": case1,
        "username": "alice_login",
        "password": "correct_password_1",
        "phone": "+4915100000001"
    })
    client.post("/api/verify/check", json={"request_id": res1.json()["request_id"], "code": vonage.STUB_CODE})
    assert clickhouse.get_account("alice_login") is not None

    # Case 2: login with wrong password -> 401
    case2 = client.post("/api/ask", json={"message": "I moved to Berlin"}).json()["case_id"]
    bad_pw = client.post("/api/verify/start", json={
        "case_id": case2,
        "username": "alice_login",
        "password": "wrong_password_99",
        "phone": "+4915100000001"
    })
    assert bad_pw.status_code == 401
    assert "invalid username or password" in bad_pw.json()["detail"]

    # Case 2: login with mismatched phone -> 409
    bad_phone = client.post("/api/verify/start", json={
        "case_id": case2,
        "username": "alice_login",
        "password": "correct_password_1",
        "phone": "+4915199999999"
    })
    assert bad_phone.status_code == 409
    assert "different phone number" in bad_phone.json()["detail"]

    # Case 2: login with correct password and phone -> 200
    good_login = client.post("/api/verify/start", json={
        "case_id": case2,
        "username": "alice_login",
        "password": "correct_password_1",
        "phone": "+4915100000001"
    })
    assert good_login.status_code == 200
    req2 = good_login.json()["request_id"]
    check2 = client.post("/api/verify/check", json={"request_id": req2, "code": vonage.STUB_CODE}).json()
    assert check2["verified"] is True


def test_account_validation_rules(client):
    case_id = client.post("/api/ask", json={"message": "I moved to Berlin"}).json()["case_id"]

    # Missing password when username is provided -> 422
    r1 = client.post(
        "/api/verify/start",
        json={"case_id": case_id, "username": "valid_user", "phone": "+4915100000000"},
    )
    assert r1.status_code == 422

    # Missing username when password is provided -> 422
    r2 = client.post(
        "/api/verify/start",
        json={"case_id": case_id, "password": "valid_password", "phone": "+4915100000000"},
    )
    assert r2.status_code == 422

    # Username too short (<3) -> 422
    r3 = client.post(
        "/api/verify/start",
        json={"case_id": case_id, "username": "ab", "password": "valid_password", "phone": "+4915100000000"},
    )
    assert r3.status_code == 422

    # Password too short (<8) -> 422
    r4 = client.post(
        "/api/verify/start",
        json={"case_id": case_id, "username": "valid_user", "password": "short", "phone": "+4915100000000"},
    )
    assert r4.status_code == 422


def test_password_hashing_security(monkeypatch):
    h1 = auth.hash_password("mysecretpassword")
    h2 = auth.hash_password("mysecretpassword")
    assert h1 != h2, "distinct random salts produce different hashes for identical passwords"
    assert auth.verify_password("mysecretpassword", h1) is True
    assert auth.verify_password("mysecretpassword", h2) is True
    assert auth.verify_password("wrongpassword", h1) is False

    # Changing server auth._SECRET does not invalidate hashes across restarts
    monkeypatch.setattr(auth, "_SECRET", b"brand_new_secret_key_1234567890")
    assert auth.verify_password("mysecretpassword", h1) is True


"""Security regressions for the Aikido AI-analysis findings #480-#493 (see SECURITY notes in the issues)."""

import time

from app import auth
from app.integrations import vonage


def _case(client) -> str:
    return client.post("/api/ask", json={"message": "I moved to Berlin"}).json()["case_id"]


def _bind(client, case_id: str, phone: str = "+4915100000009") -> str:
    r = client.post("/api/verify/start", json={"case_id": case_id, "phone": phone})
    assert r.status_code == 200, r.text
    r = client.post("/api/verify/check", json={"request_id": r.json()["request_id"], "code": vonage.STUB_CODE})
    return r.json()["token"]


# --- #480 / #486: follow-up on a phone-bound case needs the case token ---------------------------------------
def test_followup_needs_token_once_phone_is_bound(client):
    case_id = _case(client)
    assert client.post(f"/api/cases/{case_id}/followup", json={"message": "What do I bring?"}).status_code == 200
    token = _bind(client, case_id)
    r = client.post(f"/api/cases/{case_id}/followup", json={"message": "What is my name?"})
    assert r.status_code == 401
    r = client.post(f"/api/cases/{case_id}/followup", json={"message": "What do I bring?"},
                    headers={"Authorization": f"Bearer {auth.issue('someothercase')}"})
    assert r.status_code == 401
    r = client.post(f"/api/cases/{case_id}/followup", json={"message": "What do I bring?"},
                    headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200


# --- #485: Vonage outage must not turn into the stub code for an already bound case / existing account --------
def test_sms_fallback_refused_for_bound_case(client, monkeypatch):
    case_id = _case(client)
    _bind(client, case_id, "+4915100000010")
    monkeypatch.setattr(vonage, "start_verify", lambda phone: "stub-deadbeef")
    monkeypatch.setattr(vonage, "mode", lambda: "live")
    r = client.post("/api/verify/start", json={"case_id": case_id, "phone": "+4915100000010"})
    assert r.status_code == 503
    # a fresh case may still fall back (the demo keeps working when Vonage is down)
    r = client.post("/api/verify/start", json={"case_id": _case(client), "phone": "+4915100000011"})
    assert r.status_code == 200 and r.json()["mode"] == "stub (fallback)"


def test_sms_fallback_refused_for_existing_account_login(client, monkeypatch):
    creds = {"username": "carol_2fa", "password": "carol-password-1", "phone": "+4915100000012"}
    r = client.post("/api/verify/start", json={"case_id": _case(client), **creds})
    client.post("/api/verify/check", json={"request_id": r.json()["request_id"], "code": vonage.STUB_CODE})
    monkeypatch.setattr(vonage, "start_verify", lambda phone: "stub-deadbeef")
    monkeypatch.setattr(vonage, "mode", lambda: "live")
    r = client.post("/api/verify/start", json={"case_id": _case(client), **creds})
    assert r.status_code == 503


# --- #491 / #493: request_id goes into a Vonage URL: validated, and unknown ids never reach Vonage -------------
def test_verify_check_validates_and_looks_up_first(client, monkeypatch):
    calls = []
    monkeypatch.setattr(vonage, "check_verify", lambda rid, code: calls.append(rid) or True)
    r = client.post("/api/verify/check", json={"request_id": "../../v1/messages", "code": "123456"})
    assert r.status_code == 422
    r = client.post("/api/verify/check", json={"request_id": "0b6a1d2e-unknown", "code": "123456"})
    body = r.json()   # additive fields (account_token, username) are None too
    assert body["verified"] is False and not body["token"] and not body.get("account_token") and calls == []


def test_verify_start_validates_inputs(client):
    case_id = _case(client)
    for bad in ({"phone": "+49<script>"}, {"phone": "+4915100000013", "username": "dave_x", "password": "p" * 129}):
        assert client.post("/api/verify/start", json={"case_id": case_id, **bad}).status_code == 422
    assert client.post("/api/verify/start", json={"case_id": "x" * 65, "phone": "+4915100000013"}).status_code == 422


# --- #484: case tokens expire ---------------------------------------------------------------------------------
def test_case_token_expires():
    now = time.time()
    token = auth.issue("abc123def456", now=now)
    assert auth.valid("abc123def456", token, now=now + 60)
    assert not auth.valid("abc123def456", token, now=now + auth.TOKEN_TTL_S + 1)
    assert not auth.valid("abc123def456", token.replace(token.split(".")[1], str(int(now) + 10**8)))
    assert not auth.valid("other", token)
    legacy = "abc123def456." + auth._sig("abc123def456")
    assert auth.valid("abc123def456", legacy, now=auth.LEGACY_UNTIL.timestamp() - 1)
    assert not auth.valid("abc123def456", legacy, now=auth.LEGACY_UNTIL.timestamp() + 1)


# --- #482 / #493: bounded bodies and field values -------------------------------------------------------------
def test_form_values_and_bodies_are_bounded(client):
    case_id = _case(client)
    r = client.post(f"/api/cases/{case_id}/form", json={"fields": {"family_name": "x" * 501}})
    assert r.status_code == 422
    r = client.post(f"/api/cases/{case_id}/form", content=b'{"fields": {"a": "' + b"x" * 200_000 + b'"}}',
                    headers={"content-type": "application/json"})
    assert r.status_code == 413


# --- #489: SMS and code checks are rate limited per client IP ---------------------------------------------------
def test_sms_start_is_rate_limited(client, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_SMS_PER_MIN", "2")
    case_id = _case(client)
    codes = [client.post("/api/verify/start", json={"case_id": case_id, "phone": "+4915100000014"}).status_code
             for _ in range(3)]
    assert codes == [200, 200, 429]


def test_followup_is_rate_limited(client, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_FOLLOWUP_PER_MIN", "1")
    case_id = _case(client)
    url = f"/api/cases/{case_id}/followup"
    assert client.post(url, json={"message": "What do I bring?"}).status_code == 200
    assert client.post(url, json={"message": "What do I bring?"}).status_code == 429


# --- #483: Resource Consumption via forms and PDF generation is rate limited per client IP --------------------
def test_form_and_pdf_are_rate_limited(client, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_FORM_PER_MIN", "2")
    monkeypatch.setenv("RATE_LIMIT_PDF_PER_MIN", "2")
    case_id = _case(client)
    codes = [client.post(f"/api/cases/{case_id}/form", json={"fields": {"family_name": f"Name{i}"}}).status_code
             for i in range(3)]
    assert codes == [200, 200, 429]

    codes = [client.get(f"/api/cases/{case_id}/pdf").status_code
             for i in range(3)]
    assert codes == [200, 200, 429]


# --- #487: internal error text never reaches the client ---------------------------------------------------------
def test_stream_error_is_generic(client, monkeypatch):
    from app import agent

    def boom(*a, **k):
        raise RuntimeError("clickhouse password=hunter2 at 10.0.0.5")

    monkeypatch.setattr(agent, "ask", boom)
    body = client.post("/api/ask/stream", json={"message": "I moved to Berlin"}).text
    assert '"type": "error"' in body and "hunter2" not in body and "10.0.0.5" not in body


def test_actions_lookup_is_rate_limited(client, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_ACTIONS_PER_MIN", "2")
    codes = [client.get("/api/actions", params={"city": f"Zzcity{i}", "service": "anmeldung"}).status_code
             for i in range(3)]
    assert codes == [200, 200, 429]


# --- #488: password hashes carry their iteration count; old hashes still verify ----------------------------------
def test_password_hash_format_and_legacy():
    import hashlib

    h = auth.hash_password("correct horse battery")
    algo, rounds, _, _ = h.split("$")
    assert algo == "pbkdf2_sha256" and int(rounds) == auth.PBKDF2_ITERATIONS >= 600_000
    assert auth.verify_password("correct horse battery", h) and not auth.verify_password("wrong", h)
    salt = b"\x01" * 16
    legacy = f"{salt.hex()}${hashlib.pbkdf2_hmac('sha256', b'old-password', salt, 100_000).hex()}"
    assert auth.verify_password("old-password", legacy) and not auth.verify_password("other", legacy)
    assert not auth.verify_password("x", "pbkdf2_sha256$1$00$00")    # absurd iteration counts are refused

# --- #528: SSRF and LFI regression tests for admin/server.py -----------------------------------------------------
def test_admin_server_ssrf_and_lfi():
    import pytest

    from admin import server
    
    # SSRF test
    # url matching CFG["public"] exactly is allowed
    assert server.http("https://35-234-86-120.sslip.io", timeout=0.01)[0] in (0, 200, 400, 404, 502, 503, 504)
    # url matching CFG["public"] + "/" is allowed
    assert server.http("https://35-234-86-120.sslip.io/foo", timeout=0.01)[0] in (0, 200, 400, 404, 502, 503, 504)
    # SSRF attempt: prefix matches but not domain
    assert server.http("https://35-234-86-120.sslip.io.attacker.com")[1] == "SSRF attempt detected"
    
    # LFI/Path traversal tests
    with pytest.raises(ValueError, match="Path traversal detected"):
        server.read_json("/etc/passwd", None)
        
    with pytest.raises(ValueError, match="Path traversal detected"):
        server.atomic_write("/etc/passwd", "{}")


"""Live branch of app/integrations/vonage.py against a fake Vonage (httpx.MockTransport).
No network, no real keys, no real numbers (+49 30 000000 is a placeholder)."""

import httpx
import pytest

from app.integrations import vonage

PHONE = "+49 30 000000"


@pytest.fixture
def fake_vonage(monkeypatch):
    """Install a handler; returns the list of requests Vonage 'received'."""
    monkeypatch.setenv("VONAGE_API_KEY", "test-key")
    monkeypatch.setenv("VONAGE_API_SECRET", "test-secret")
    seen: list[httpx.Request] = []

    def install(handler):
        def record(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return handler(request)

        monkeypatch.setattr(
            vonage,
            "_client",
            lambda: httpx.Client(base_url=vonage.BASE_URL, transport=httpx.MockTransport(record)),
        )
        return seen

    return install


def test_start_verify_success_sends_e164_without_plus(fake_vonage):
    seen = fake_vonage(lambda r: httpx.Response(202, json={"request_id": "req-1"}))
    assert vonage.start_verify(PHONE) == "req-1"
    assert seen[0].url.path == "/v2/verify"
    assert b'"to":"4930000000"' in seen[0].content.replace(b" ", b"")


def test_check_verify_right_and_wrong_code(fake_vonage):
    fake_vonage(lambda r: httpx.Response(200 if b"111111" in r.content else 400, json={}))
    assert vonage.check_verify("req-1", "111111") is True
    assert vonage.check_verify("req-1", "999999") is False


def test_check_verify_too_many_attempts_is_clear_429(fake_vonage):
    fake_vonage(lambda r: httpx.Response(429, json={"title": "Rate Limit Hit"}))
    with pytest.raises(vonage.VonageError) as err:
        vonage.check_verify("req-1", "999999")
    assert err.value.status == 429

def test_check_verify_api_down_gives_clear_503(fake_vonage):
    fake_vonage(lambda r: httpx.Response(502, json={}))
    with pytest.raises(vonage.VonageError) as err:
        vonage.check_verify("req-1", "123456")
    assert err.value.status == 503
    assert "temporarily unavailable" in str(err.value).lower()


def test_start_verify_409_cancels_open_request_and_retries(fake_vonage):
    calls = {"post": 0}

    def handler(r: httpx.Request) -> httpx.Response:
        if r.method == "DELETE":
            return httpx.Response(204)
        calls["post"] += 1
        if calls["post"] == 1:
            return httpx.Response(409, json={"title": "Conflict", "request_id": "old"})
        return httpx.Response(202, json={"request_id": "new"})

    seen = fake_vonage(handler)
    assert vonage.start_verify(PHONE) == "new"
    assert [(r.method, r.url.path) for r in seen] == [
        ("POST", "/v2/verify"),
        ("DELETE", "/v2/verify/old"),
        ("POST", "/v2/verify"),
    ]


def test_start_verify_409_that_cannot_be_cancelled_gives_clear_error(fake_vonage):
    fake_vonage(lambda r: httpx.Response(409, json={"title": "Conflict", "request_id": "old"}))
    with pytest.raises(vonage.VonageError) as err:
        vonage.start_verify(PHONE)
    assert err.value.status == 409
    assert "already sent" in str(err.value)


def test_start_verify_invalid_phone_422_gives_clear_400(fake_vonage):
    fake_vonage(lambda r: httpx.Response(422, json={"title": "Invalid params", "detail": "Invalid params"}))
    with pytest.raises(vonage.VonageError) as err:
        vonage.start_verify(PHONE)
    assert err.value.status == 400
    assert "invalid phone number" in str(err.value).lower()

def test_start_verify_trial_number_rejected_falls_back_to_stub(fake_vonage):
    fake_vonage(lambda r: httpx.Response(403, json={"title": "Forbidden", "detail": "Non-whitelisted destination"}))
    req_id = vonage.start_verify(PHONE)
    assert req_id.startswith("stub-")


def test_timeout_falls_back_to_stub_gracefully(fake_vonage, client):
    def boom(r):
        raise httpx.ReadTimeout("slow", request=r)

    case_id = client.post("/api/ask", json={"message": "Ich ziehe von Bonn nach Berlin."}).json()["case_id"]
    fake_vonage(boom)
    r = client.post("/api/verify/start", json={"case_id": case_id, "username": "testuser_timeout",
                                          "password": "password123", "phone": PHONE})
    assert r.status_code == 200
    assert r.json()["request_id"].startswith("stub-")
    assert r.json()["mode"] == "stub (fallback)" 


def test_timeout_falls_back_to_stub(fake_vonage):
    def boom(r):
        raise httpx.ConnectTimeout("slow", request=r)

    fake_vonage(boom)
    req_id = vonage.start_verify(PHONE)
    assert req_id.startswith("stub-")


def test_send_sms_failure_returns_false(fake_vonage):
    fake_vonage(lambda r: httpx.Response(422, json={"title": "Invalid"}))
    assert vonage.send_sms(PHONE, "Reminder") is False

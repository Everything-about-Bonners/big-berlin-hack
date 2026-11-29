"""Admin dashboard service (admin/server.py): auth (no token / wrong token -> 401), sessions, CSRF guard and input
validation. Runs the real HTTP server on a random port with temporary files; no docker, no deploys."""

import http.client
import json
import threading
from http.server import ThreadingHTTPServer

import pytest

from admin import server

TOKEN = "test-admin-token-0123456789abcdef"


@pytest.fixture
def srv(tmp_path, monkeypatch):
    env = tmp_path / "app.env"
    env.write_text(f"GEMINI_API_KEY=AIza-very-secret-value\nADMIN_TOKEN={TOKEN}\n")
    settings = tmp_path / "settings.json"
    monkeypatch.delenv("ADMIN_TOKEN", raising=False)
    monkeypatch.setitem(server.CFG, "app_env", str(env))
    monkeypatch.setitem(server.CFG, "settings", str(settings))
    monkeypatch.setitem(server.CFG, "audit", str(tmp_path / "audit.jsonl"))
    monkeypatch.setitem(server.CFG, "deploy_dir", str(tmp_path / "deploy"))
    monkeypatch.setitem(server.CFG, "app", "http://127.0.0.1:9")       # nothing listens: health calls fail fast
    monkeypatch.setitem(server.CFG, "secure_cookie", False)
    monkeypatch.setattr(server, "start_job", lambda *a, **k: (200, {"ok": True, "job": 1}))   # never deploy
    server.SESSIONS.clear()
    server._fails.clear()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield {"port": httpd.server_address[1], "env": env, "settings": settings, "tmp": tmp_path}
    httpd.shutdown()


def call(srv, method, path, body=None, headers=None, raw=None):
    c = http.client.HTTPConnection("127.0.0.1", srv["port"], timeout=10)
    h = dict(headers or {})
    data = raw
    if body is not None:
        data = json.dumps(body)
        h.setdefault("Content-Type", "application/json")
    c.request(method, path, body=data, headers=h)
    r = c.getresponse()
    text = r.read().decode()
    try:
        payload = json.loads(text)
    except ValueError:
        payload = text
    return r.status, payload, r


def login(srv, token=TOKEN, name="Tester"):
    s, body, r = call(srv, "POST", "/admin/api/login", {"token": token, "name": name})
    cookie = (r.getheader("Set-Cookie") or "").split(";")[0]
    return s, body, cookie, r.getheader("Set-Cookie") or ""


def test_page_is_public_but_has_no_data(srv):
    s, page, r = call(srv, "GET", "/admin")
    assert s == 200 and "Admin token" in page and "AIza" not in page
    assert "script-src 'self'" in r.getheader("Content-Security-Policy")
    assert r.getheader("X-Frame-Options") == "DENY"


@pytest.mark.parametrize("path", ["/admin/api/overview", "/admin/api/config", "/admin/api/keys", "/admin/api/logs",
                                  "/admin/api/audit", "/admin/api/me"])
def test_no_token_is_401(srv, path):
    assert call(srv, "GET", path)[0] == 401


def test_wrong_token_is_401(srv):
    assert call(srv, "GET", "/admin/api/config", headers={"Authorization": "Bearer nope"})[0] == 401
    assert call(srv, "GET", "/admin/api/config", headers={"Cookie": "bbh_admin=forged"})[0] == 401
    s, body, cookie, _ = login(srv, token="wrong-token-wrong-token")
    assert s == 401 and not cookie
    assert call(srv, "POST", "/admin/api/config", {"settings": {}})[0] == 401


def test_bearer_and_session_cookie(srv):
    s, cfg, _ = call(srv, "GET", "/admin/api/config", headers={"Authorization": f"Bearer {TOKEN}"})
    assert s == 200 and "flags" in cfg["settings"]
    s, body, cookie, set_cookie = login(srv)
    assert s == 200 and body["user"] == "Tester"
    assert "HttpOnly" in set_cookie and "SameSite=Strict" in set_cookie and "Path=/admin" in set_cookie
    assert TOKEN not in set_cookie
    s, me, _ = call(srv, "GET", "/admin/api/me", headers={"Cookie": cookie})
    assert s == 200 and me["user"] == "Tester"
    call(srv, "POST", "/admin/api/logout", {}, headers={"Cookie": cookie})
    assert call(srv, "GET", "/admin/api/me", headers={"Cookie": cookie})[0] == 401


def test_login_disabled_without_token(srv):
    srv["env"].write_text("GEMINI_API_KEY=x\n")
    assert login(srv)[0] == 401
    srv["env"].write_text("ADMIN_TOKEN=short\n")             # too short tokens never work
    assert login(srv, token="short")[0] == 401


def test_login_rate_limited(srv):
    for _ in range(server.LOGIN_FAILS_PER_10_MIN):
        assert login(srv, token="bad-bad-bad-bad-bad")[0] == 401
    assert login(srv)[0] == 429                               # even the right token, for 10 minutes


def test_post_requires_json(srv):
    _, _, cookie, _ = login(srv)
    s, _, _ = call(srv, "POST", "/admin/api/action", raw="action=deploy",
                   headers={"Cookie": cookie, "Content-Type": "application/x-www-form-urlencoded"})
    assert s == 415


def _valid_settings():
    s = server.effective_settings()
    s["official_domains"] = ["berlin.de", "service.berlin.de"]
    return s


def test_config_validation(srv):
    auth = {"Authorization": f"Bearer {TOKEN}"}
    cases = [
        ({"official_domains": ["not a domain!"]}, "not a domain"),
        ({"official_domains": []}, "empty"),
        ({"flags": {"voice": "yes"}}, "on/off"),
        ({"languages": ["de"]}, "English"),
        ({"languages": ["en", "xx"]}, "languages"),
        ({"limits": {**_valid_settings()["limits"], "rate_per_min": 0}}, "between"),
        ({"limits": {**_valid_settings()["limits"], "rate_per_day": 5, "rate_per_min": 10}}, "per day"),
        ({"models": {"answer": "evil-model", "understand": "gemini-3.5-flash"}}, "known model"),
        ({"cache": {"answer_ttl_s": -1}}, "TTL"),
        ({"content": {"maintenance": "on"}}, "on/off"),
        ({"content": {"maintenance": False, "announcement": "x" * 501}}, "500"),
        ({"min_official": 11}, "between"),
    ]
    for patch, msg in cases:
        s, body, _ = call(srv, "POST", "/admin/api/config", {"settings": {**_valid_settings(), **patch}}, headers=auth)
        assert s == 400 and msg in body["error"], (patch, body)
    assert not srv["settings"].exists()                        # nothing written on invalid input
    good = {**_valid_settings(), "flags": {**_valid_settings()["flags"], "voice": False}}
    s, body, _ = call(srv, "POST", "/admin/api/config", {"settings": good}, headers=auth)
    assert s == 200 and any("flags.voice" in c for c in body["changes"])
    written = json.loads(srv["settings"].read_text())
    assert written["flags"]["voice"] is False and written["official_domains"] == ["berlin.de", "service.berlin.de"]
    audit = (srv["tmp"] / "audit.jsonl").read_text()
    assert "flags.voice: true → false" in audit and '"login": "api"' in audit


def test_keys_never_show_values_and_validate(srv):
    auth = {"Authorization": f"Bearer {TOKEN}"}
    s, body, _ = call(srv, "GET", "/admin/api/keys", headers=auth)
    assert s == 200 and "AIza" not in json.dumps(body) and TOKEN not in json.dumps(body)
    rows = {k["name"]: k for k in body["keys"]}
    assert rows["GEMINI_API_KEY"]["set"] and not rows["TAVILY_API_KEY"]["set"]
    bad_inputs = [({"name": "lower case", "value": "x"}, "key name"),
                  ({"name": "NEW_KEY", "value": "a\nb"}, "one line"),
                  ({"name": "NEW_KEY", "value": ""}, "empty"), ({"name": "ADMIN_TOKEN", "remove": True}, "cannot"),
                  ({"name": "NOT_THERE", "remove": True}, "not in the key file")]
    for bad, msg in bad_inputs:
        s, r, _ = call(srv, "POST", "/admin/api/key", bad, headers=auth)
        assert s == 400 and msg in r["error"], (bad, r)
    new = {"name": "TAVILY_API_KEY", "value": "tvly-" + "dummy-123456"}
    s, r, _ = call(srv, "POST", "/admin/api/key", new, headers=auth)
    assert s == 200 and r["ok"]
    assert "TAVILY_API_KEY=tvly-" + "dummy-123456" in srv["env"].read_text()  # aikido-ignore
    assert oct(srv["env"].stat().st_mode)[-3:] == "600"
    assert "tvly-dummy" not in (srv["tmp"] / "audit.jsonl").read_text()


def test_actions_need_confirm(srv):
    auth = {"Authorization": f"Bearer {TOKEN}"}
    for act in ("deploy", "rollback", "restart", "clear_cache"):
        assert call(srv, "POST", "/admin/api/action", {"action": act}, headers=auth)[0] == 400
    assert call(srv, "POST", "/admin/api/action", {"action": "rm -rf", "confirm": True}, headers=auth)[0] == 400
    assert call(srv, "POST", "/admin/api/action", {"action": "smoke"}, headers=auth)[0] == 200


def test_redaction():
    out = server.redact("key=" + "AIza" + "DummyAbc123def456 +49 151 12345678 a.b@x.de 83.135.183.58 "
                        "req 0123456789abcdef0123456789abcdef Bearer: " + "tvly-" + "dummydef123456")
    assert "AIza" not in out and "151 1234" not in out and "a.b@x.de" not in out and "183.58" not in out
    assert "tvly-dummy" not in out and "0123456789abcdef0123456789abcdef" in out  # request ids read (aikido-ignore)

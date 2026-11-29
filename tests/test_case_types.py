"""Case types (app/case_types.py): validation, the engine reading them (mock Gemini), disabling, form_ids, the
default seed reproducing today's behaviour, and the admin dashboard endpoints (auth, save, audit)."""

import json

import pytest

from app import agent, case_types, live_config
from app.integrations import gemini, tavily
from app.models import ChecklistItem, Situation, Source

FORMS = {"berlin-anmeldung", "kg1", "wohngeld-be", "karlsruhe-abmeldung"}
DOMAINS = {"berlin.de", "make-it-in-germany.com", "bamf.de", "arbeitsagentur.de"}


def custom(**kw) -> dict:
    t = {"id": "kita", "enabled": True, "names": {"en": "Daycare place (Kita)", "de": "Kita-Platz"},
         "description": "A daycare place (Kita) and the Kita-Gutschein for a child.",
         "examples": ["How do I get a Kita place in Berlin?", "Where do I apply for a Kita-Gutschein?"],
         "form_ids": [], "search_queries": ["Kita-Gutschein beantragen Jugendamt {city}"],
         "preferred_domains": ["berlin.de"], "must_include": ["Kita-Gutschein"],
         "clarify_questions": [{"id": "age", "question": "How old is your child?",
                                "options": ["Under 1", "1-3", "Over 3"]}],
         "checklist_notes": ["Mention that the Kita-Gutschein comes before the contract."],
         "needs_registration": True, "needs_city": True,
         "quick_start": {"enabled": True, "label": {"en": "Kita"}, "prompt": {"en": "How do I get a Kita place?"}}}
    t.update(kw)
    return t


@pytest.fixture
def settings(tmp_path, monkeypatch):
    f = tmp_path / "live.json"
    monkeypatch.setenv("APP_SETTINGS_PATH", str(f))

    def write(data):
        f.write_text(json.dumps(data))
        live_config.reset_cache()
    return write


# ---------- validation ----------
def test_defaults_are_valid_and_cover_the_plan():
    out = case_types.validate_all(case_types.defaults(), None, None)
    ids = [t["id"] for t in out]
    for i in ("anmeldung", "abmeldung", "residence_permit", "kindergeld", "elterngeld", "wohngeld", "buergergeld",
              "tax_id_elster", "gewerbe", "health_insurance", "bank_account", "rundfunkbeitrag", "driving_licence"):
        assert i in ids
    assert all(case_types.is_default(t) for t in out)


@pytest.mark.parametrize("change,msg", [
    ({"id": "Bad Id"}, "lowercase"),
    ({"id": "other"}, "reserved"),
    ({"names": {"de": "nur deutsch"}}, "English is required"),
    ({"names": {"en": "x", "xx": "y"}}, "unknown language"),
    ({"examples": ["only one"]}, "2–5"),
    ({"form_ids": ["no-such-form"]}, "not in the form library"),
    ({"search_queries": ["Kita {stadt}"]}, "{city}"),
    ({"preferred_domains": ["example.com"]}, "not on the official allowlist"),
    ({"clarify_questions": [{"id": "a", "question": "Q?", "options": ["one"]}]}, "options"),
    ({"clarify_questions": [{"id": "a", "question": "Q", "options": ["1", "2"]}] * 4}, "at most 3"),
    ({"needs_registration": "maybe"}, "yes, no or auto"),
    ({"quick_start": {"enabled": True, "prompt": {}}}, "English is required"),
    ({"description": ""}, "required"),
])
def test_validation_messages(change, msg):
    with pytest.raises(ValueError, match=msg.replace("{", r"\{").replace("}", r"\}")):
        case_types.validate_type(custom(**change), FORMS, DOMAINS)


def test_validate_all_rejects_duplicates_and_deleting_builtins():
    base = case_types.defaults()
    with pytest.raises(ValueError, match="twice"):
        case_types.validate_all(base + [base[0]])
    with pytest.raises(ValueError, match="cannot be deleted"):
        case_types.validate_all([t for t in base if t["id"] != "kindergeld"])
    assert case_types.validate_all(base + [custom()], None, None)[-1]["id"] == "kita"


def test_form_ids_are_checked_against_the_library():
    assert case_types.validate_type(custom(form_ids=["kg1"]), FORMS, DOMAINS)["form_ids"] == ["kg1"]
    assert case_types.validate_type(custom(form_ids=None), FORMS, DOMAINS)["form_ids"] is None   # automatic
    # the app: an unknown form id (e.g. removed from the library) is ignored, not fatal
    t = case_types.lenient([custom(form_ids=["kg1", "gone"])], FORMS, DOMAINS)
    assert next(x for x in t if x["id"] == "kita")["form_ids"] == ["kg1"]


def test_broken_config_never_breaks_anything(settings):
    for bad in ("nope", [], [{"id": 5}], {"a": 1}):
        settings({"case_types": bad})
        assert [t["id"] for t in live_config.case_types()] == list(case_types.DEFAULT_IDS)
    settings({"case_types": [custom(), {"id": "broken"}]})
    ids = [t["id"] for t in live_config.case_types()]
    assert "kita" in ids and "broken" not in ids and all(i in ids for i in case_types.LEGACY)


def test_must_include_keyword_matching():
    assert case_types.has_keyword("Go to the Auslaenderbehoerde", "Ausländerbehörde")
    assert case_types.has_keyword("Ask the embassy (Botschaft)", "Ausländerbehörde|Botschaft")
    assert not case_types.has_keyword("Register at the Bürgeramt", "Jobcenter")


# ---------- engine ----------
def test_understand_enum_and_prompt_follow_the_config(settings, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    seen = {}

    def fake_call(key, payload, **kw):
        seen["payload"] = payload
        return {"service": "kita", "topic": "daycare place", "people": 1, "language": "en", "to_city": "Berlin"}

    monkeypatch.setattr(gemini, "_call_gemini", fake_call)
    off = [dict(t, enabled=False) if t["id"] == "kindergeld" else t for t in case_types.defaults()]
    settings({"case_types": off + [custom()]})
    s = gemini.understand("How do I get a Kita place in Berlin?")
    assert s.service == "other" and s.case_type == "kita"
    enum = seen["payload"]["generationConfig"]["responseSchema"]["properties"]["service"]["enum"]
    assert "kita" in enum and "kindergeld" not in enum and enum[-2:] == ["other", "out_of_scope"]
    assert "Kita-Gutschein" in seen["payload"]["systemInstruction"]["parts"][0]["text"]


def test_disabled_type_falls_back_to_other(settings, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(gemini, "_call_gemini", lambda *a, **k: {"service": "kindergeld", "people": 1})
    settings({"case_types": [dict(t, enabled=t["id"] != "kindergeld") for t in case_types.defaults()]})
    s = gemini.understand("child benefit for my baby")
    assert s.service == "other" and s.case_type is None
    assert gemini.classify("Kindergeld for my baby") == "other"          # keyword fallback too
    settings({})
    assert gemini.classify("Kindergeld for my baby") == "kindergeld"


def test_custom_type_end_to_end(settings, monkeypatch, client):
    """A configured type drives search queries + domains, form, registration, writer notes, must-include rewrite,
    clarify questions and the intro pill."""
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("TAVILY_API_KEY", "test-key")
    settings({"case_types": case_types.defaults() + [custom(form_ids=["kg1"])]})
    monkeypatch.setattr(gemini, "understand", lambda msg, today=None, timeout=None: Situation(
        service="other", case_type="kita", topic="daycare place", to_city="Berlin", language="en"))
    queries, writes = [], []

    def fake_search(query, domains=None, **kw):
        queries.append((query, domains))
        url = ("https://service.berlin.de/dienstleistung/120686/" if "Anmeldung" in query
               else "https://www.berlin.de/sen/jugend/kita-gutschein/")
        return [tavily.Page(title="Kita" if "Kita" in query else "Anmeldung", url=url, content="x",
                            as_of="2026-11-29")]

    def fake_write(situation, pages, question=None, timeout=None, **kw):
        writes.append(kw)
        src = [Source(title="Kita", url="https://www.berlin.de/sen/jugend/kita-gutschein/", as_of="2026-11-29")]
        title = "Apply for the Kita-Gutschein" if kw.get("missing") else "Find a daycare"
        return "Kita plan", [ChecklistItem(id=f"s{i}", title=f"{title} {i}", detail="d", due_label="", sources=src)
                             for i in range(3)]

    monkeypatch.setattr(tavily, "search_official", fake_search)
    monkeypatch.setattr(gemini, "write_checklist", fake_write)
    monkeypatch.setattr(gemini, "mode", lambda: "live")
    monkeypatch.setattr(tavily, "mode", lambda: "live")
    r = client.post("/api/ask", json={"message": "How do I get a Kita place in Berlin?"}).json()
    assert r["situation"]["case_type"] == "kita"
    assert any(q == "Kita-Gutschein beantragen Jugendamt Berlin" and "berlin.de" in d for q, d in queries)
    assert any(q.startswith("Anmeldung Wohnung Berlin") for q, _ in queries)        # needs_registration: true
    assert writes[0]["notes"] == ["Mention that the Kita-Gutschein comes before the contract."]
    assert writes[0]["must_include"] == ["Kita-Gutschein"] and writes[-1]["missing"] == ["Kita-Gutschein"]
    assert any("Kita-Gutschein" in i["title"] for i in r["checklist"])           # the rewrite was kept
    assert r["form_id"] == "kg1"                                                 # federal form from form_ids

    monkeypatch.setattr(gemini, "understand", lambda msg, today=None, timeout=None: Situation(
        service="other", case_type="kita", language="en"))
    q = client.post("/api/clarify", json={"message": "How do I get a Kita place?"}).json()["questions"]
    assert q == [{"id": "age", "question": "How old is your child?", "options": ["Under 1", "1-3", "Over 3"]}]
    pills = client.get("/api/config").json()["quick_start"]
    assert {"id": "kita", "label": {"en": "Kita"}, "prompt": {"en": "How do I get a Kita place?"}} in pills


def test_form_ids_limit_the_form_but_city_forms_win(settings):
    settings({})
    assert agent.determine_form_id("Berlin", "anmeldung", case_type="anmeldung") == "berlin-anmeldung"
    types = case_types.defaults()
    for t in types:
        if t["id"] == "anmeldung":
            t["form_ids"] = ["berlin-anmeldung", "karlsruhe-anmeldung"]
        if t["id"] == "kindergeld":
            t["form_ids"] = []
    settings({"case_types": types})
    assert agent.determine_form_id("Berlin", "anmeldung", case_type="anmeldung") == "berlin-anmeldung"
    assert agent.determine_form_id("Karlsruhe", "anmeldung", case_type="anmeldung") == "karlsruhe-anmeldung"
    assert agent.determine_form_id("Dortmund", "anmeldung", case_type="anmeldung") == "not-supported"
    assert agent.determine_form_id("Berlin", "kindergeld", case_type="kindergeld") == "not-supported"


def test_default_seed_reproduces_todays_behaviour(settings):
    settings({})
    assert agent.search_plan("kindergeld", "Berlin", "x") == [
        agent.SERVICE_QUERIES["kindergeld"].format(city="Berlin"),
        "Anmeldung Wohnung Berlin Bürgeramt Unterlagen Frist offizielle Seite"]
    assert agent.search_plan("anmeldung", "Berlin", "x") == [
        "Anmeldung Wohnung Berlin Bürgeramt Unterlagen Frist offizielle Seite"]
    assert agent.types_fingerprint() == ""
    old = Situation(service="anmeldung", to_city="Berlin")
    new = Situation(service="anmeldung", to_city="Berlin", case_type="anmeldung")
    assert agent.situation_key(old) == agent.situation_key(new)          # cache keys stay compatible
    assert agent.determine_form_id("Berlin", "kindergeld", case_type="kindergeld") == "kg1"
    pills = [p["prompt"]["en"] for p in live_config.quick_starts()]
    assert pills == ["I moved from Bonn to Berlin. How do I register?",
                     "I just had a baby and want to apply for child benefit.",
                     "My rent is too high for my income. Can I get housing benefit?"]
    # an edited type changes the keys (no stale cached answer)
    types = case_types.defaults()
    types[0]["examples"].append("Anmeldung in Köln?")
    settings({"case_types": types})
    assert agent.types_fingerprint() != "" and agent.situation_key(new) != agent.situation_key(old)


def test_case_type_needs_city_and_registration(settings):
    settings({})
    s = Situation(service="other", case_type="health_insurance", topic="insurance for freelancers", needs_city=True)
    agent.resolve_city(s)
    assert s.to_city is None and not s.city_assumed
    s = Situation(service="other", case_type="buergergeld", topic="Bürgergeld", needs_registration=False)
    assert agent.registration_needed(s, leaving=False) is True


def test_admin_test_endpoint_needs_the_admin_token(client, monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "x" * 20)
    assert client.post("/api/admin/case-types/test", json={"message": "hi"}).status_code == 401
    assert client.post("/api/admin/case-types/test", json={"message": "hi"},
                       headers={"Authorization": "Bearer wrong"}).status_code == 401
    r = client.post("/api/admin/case-types/test", json={"message": "How do I register in Berlin?"},
                    headers={"Authorization": "Bearer " + "x" * 20})
    assert r.status_code == 200 and r.json()["service"] in ("anmeldung", "other")
    r = client.post("/api/admin/case-types/test", json={"message": "x", "case_types": [{"id": "bad id"}]},
                    headers={"Authorization": "Bearer " + "x" * 20})
    assert r.status_code == 400


# ---------- admin dashboard ----------
@pytest.fixture
def admin(tmp_path, monkeypatch):
    import threading
    from http.server import ThreadingHTTPServer

    from admin import server
    from tests.test_admin import TOKEN
    env = tmp_path / "app.env"
    env.write_text(f"ADMIN_TOKEN={TOKEN}\n")
    monkeypatch.delenv("ADMIN_TOKEN", raising=False)
    monkeypatch.setitem(server.CFG, "app_env", str(env))
    monkeypatch.setitem(server.CFG, "settings", str(tmp_path / "settings.json"))
    monkeypatch.setitem(server.CFG, "audit", str(tmp_path / "audit.jsonl"))
    monkeypatch.setitem(server.CFG, "deploy_dir", str(agent.__file__).rsplit("/app/", 1)[0])  # this checkout
    monkeypatch.setitem(server.CFG, "app", "http://127.0.0.1:9")
    monkeypatch.setitem(server.CFG, "secure_cookie", False)
    server.SESSIONS.clear()
    server._fails.clear()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield {"port": httpd.server_address[1], "settings": tmp_path / "settings.json", "tmp": tmp_path}
    httpd.shutdown()


def test_admin_case_type_endpoints(admin):
    from tests.test_admin import call, login
    for method, path in (("GET", "/admin/api/case-types"), ("POST", "/admin/api/case-types"),
                         ("POST", "/admin/api/case-types/test")):
        assert call(admin, method, path, {} if method == "POST" else None)[0] == 401
    _, _, cookie, _ = login(admin)
    h = {"Cookie": cookie}
    s, body, _ = call(admin, "GET", "/admin/api/case-types", headers=h)
    assert s == 200 and not body["custom"] and len(body["case_types"]) == len(case_types.DEFAULTS)
    assert any(f["form_id"] == "kg1" for f in body["forms"])
    # a config save keeps the case types and vice versa
    admin["settings"].write_text(json.dumps({"flags": {"voice": False}}))
    types = body["case_types"] + [custom(form_ids=["kg1"])]
    s, out, _ = call(admin, "POST", "/admin/api/case-types", {"case_types": types}, headers=h)
    assert s == 200 and out["changes"] == ["+kita"]
    saved = json.loads(admin["settings"].read_text())
    assert saved["flags"] == {"voice": False} and saved["case_types"][-1]["id"] == "kita"
    s, out, _ = call(admin, "POST", "/admin/api/case-types",
                     {"case_types": types[:-1] + [custom(form_ids=["nope"])]}, headers=h)
    assert s == 400 and "not in the form library" in out["error"]
    _, cfg, _ = call(admin, "GET", "/admin/api/config", headers=h)
    s, _, _ = call(admin, "POST", "/admin/api/config", {"settings": cfg["settings"]}, headers=h)
    assert s == 200 and json.loads(admin["settings"].read_text())["case_types"][-1]["id"] == "kita"
    audit = (admin["tmp"] / "audit.jsonl").read_text()
    assert '"case_types"' in audit and "+kita" in audit
    s, out, _ = call(admin, "POST", "/admin/api/case-types/test", {"message": "Kita?"}, headers=h)
    assert s == 400 and "not reachable" in out["error"]                # the app is not running in tests


def test_admin_dry_run_and_ui_script(admin):
    from tests.test_admin import call, login
    _, _, cookie, _ = login(admin)
    h = {"Cookie": cookie}
    s, page, _ = call(admin, "GET", "/admin/casetypes.js")
    assert s == 200 and "ctSave" in page
    s, out, _ = call(admin, "POST", "/admin/api/case-types", {"case_types": case_types.defaults(), "dry_run": True},
                     headers=h)
    assert s == 200 and out["ok"] and not admin["settings"].exists()            # validated, nothing written
    s, out, _ = call(admin, "POST", "/admin/api/case-types",
                     {"case_types": case_types.defaults() + [custom(examples=["one"])], "dry_run": True}, headers=h)
    assert s == 400 and "kita: example questions" in out["error"]

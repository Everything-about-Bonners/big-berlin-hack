"""Snap a letter (app/letters.py): schema validation, masking, deadline computation, plan integration, reminders,
SMS only for verified phones, size cap, rate limit, kill switch, and the image is never stored."""

import base64
import json
from datetime import date, datetime, timezone

import pytest
from pydantic import ValidationError

from app import auth, letters, live_config, store
from app.integrations import clickhouse, vonage

JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 400 + b"SECRET-PIXELS-1234"
B64 = base64.b64encode(JPEG).decode()
PDF = b"%PDF-1.4\n" + b"0" * 400


def fake_extract(**over):
    base = {"is_letter": True, "sender_office": "Bezirksamt Mitte von Berlin", "law_area": "general",
            "letter_type": "Aufforderung", "subject": "Bitte um Unterlagen", "letter_date": "2026-11-20",
            "key_facts": ["Send a copy of your passport"], "deadline_date": "2026-12-12",
            "deadline_relative": None, "deadline_action": "send_documents",
            "deadline_action_text": "Send the missing documents", "amount_eur": None,
            "reference_number": "AZ-2026-998877", "explanation": "The office needs papers from you.",
            "next_steps": [{"title": "Collect the papers", "detail": "Passport copy"},
                           {"title": "Send them", "detail": "By post or email"}],
            "consult_advice": False, "advice_reason": None, "language": "en"}
    base.update(over)
    return letters.LetterExtract(**base)


@pytest.fixture
def gem(monkeypatch):
    """Replace the Gemini vision call; record what it was given."""
    calls = []

    def run(data, mime, language, **over):
        calls.append({"bytes": len(data), "mime": mime, "language": language})
        return fake_extract(**gem.over), "live"
    gem = type("G", (), {})()
    gem.over = {}
    gem.calls = calls
    monkeypatch.setattr(letters, "extract", run)
    monkeypatch.setattr(letters, "find_sources", lambda x, relative: ([], None))
    return gem


def post(client, **kw):
    headers = kw.pop("headers", {})
    body = {"image": B64, "mime": "image/jpeg", **kw}
    return client.post("/api/letters", json=body, headers=headers)


# ---------------------------------------------------------------- deadlines

def rel(amount, unit, starts="bekanntgabe"):
    return letters.RelativePeriod(amount=amount, unit=unit, starts=starts)


def test_one_month_after_bekanntgabe_adds_four_post_days():
    # Letter 2026-11-02 (Mon) -> delivered 2026-11-06 (Fri) -> +1 month = 2026-12-06 (Sun) -> Mon 2026-12-07
    d, why = letters.compute_deadline(rel(1, "months"), date(2026, 11, 2), "general", today=date(2026, 11, 10))
    assert d == date(2026, 12, 7)
    assert "§ 41 Abs. 2 VwVfG" in " ".join(why) and "§ 31 Abs. 3 VwVfG" in " ".join(why)


def test_social_law_cites_sgb_x_and_weeks():
    d, why = letters.compute_deadline(rel(2, "weeks", "zugang"), date(2026, 11, 23), "social", today=date(2026, 11, 29))
    assert d == date(2026, 12, 11)     # 23 + 4 = 27 Nov, + 14 days = 11 Dec (Fri)
    assert "§ 37 Abs. 2 SGB X" in " ".join(why)


def test_month_end_and_holiday_rules():
    assert letters.add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)          # § 188 Abs. 3 BGB
    assert letters.add_months(date(2028, 1, 31), 1) == date(2028, 2, 29)          # leap year
    assert letters.add_months(date(2026, 12, 15), 1) == date(2027, 1, 15)
    assert letters.next_working_day(date(2026, 12, 25)) == date(2026, 12, 28)      # Christmas Fri + weekend
    assert letters.next_working_day(date(2027, 3, 26)) == date(2027, 3, 30)    # Good Friday..Easter Monday
    assert letters.next_working_day(date(2026, 12, 1)) == date(2026, 12, 1)


def test_relative_from_letter_date_and_unknown_date():
    d, _ = letters.compute_deadline(rel(10, "days", "letter_date"), date(2026, 12, 1), today=date(2026, 12, 2))
    assert d == date(2026, 12, 11)
    d, why = letters.compute_deadline(rel(7, "days"), None, today=date(2026, 12, 1))
    assert d == date(2026, 12, 8) and "today" in why[0]


def test_build_letter_prefers_stated_date_and_computes_relative():
    assert letters.build_letter(fake_extract())["deadline"] == "2026-12-12"
    rec = letters.build_letter(fake_extract(deadline_date=None,
                                            deadline_relative={"amount": 1, "unit": "months",
                                                               "starts": "bekanntgabe", "quote": "q"}),
                               today=date(2026, 11, 29))
    assert rec["deadline_kind"] == "computed" and rec["deadline"] == "2026-12-24"   # 20 Nov + 4 = 24 Nov + 1 month


# ---------------------------------------------------------------- schema + masking

def test_schema_rejects_garbage_and_normalises_enums():
    x = letters.LetterExtract(letter_type="Unknown", deadline_action="dance", deadline_date="12.12.2026")
    assert x.letter_type == "Other" and x.deadline_action == "other" and x.deadline_date is None
    with pytest.raises(ValidationError):
        letters.LetterExtract(next_steps=[{"title": ""}])
    with pytest.raises(ValidationError):
        letters.LetterExtract(deadline_relative={"amount": 0, "unit": "days"})


def test_masking_iban_tax_id_passport_social_insurance():
    text = ("Bitte zahlen Sie auf DE89 3704 0044 0532 0130 00. Steuer-ID 12 345 678 901, Pass C01X00T47, "
            "RV-Nr 65 170839 J 003. Betrag 55,08 EUR am 12.12.2026.")
    m = letters.mask_text(text)
    for secret in ("3704 0044", "345 678", "C01X00T47", "170839"):
        assert secret not in m
    assert "55,08" in m and "12.12.2026" in m          # amounts and dates stay readable
    assert letters.mask_reference("AZ-2026-998877") == "•••877"
    x = letters.mask_extract(fake_extract(explanation="IBAN DE89370400440532013000 please",
                                          key_facts=["Tax ID 12345678901"]))
    assert "0532013000" not in x.explanation and "12345678901" not in x.key_facts[0]
    assert x.reference_number == "•••877"
    steps = [{"title": "Send", "detail": "Quote Aktenzeichen LEA-IV-2026-48213"},
             {"title": "Ref", "detail": "lea iv 2026 48213 again"}]
    x = letters.mask_extract(fake_extract(reference_number="LEA-IV-2026-48213", next_steps=steps))
    assert all("48213" not in s.detail for s in x.next_steps) and "•••213" in x.next_steps[0].detail


# ---------------------------------------------------------------- endpoint

def test_new_case_from_letter_never_stores_the_image(client, gem):
    r = post(client, language="en")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["new_case"] and body["owner_token"]
    assert body["letter"]["deadline"] == "2026-12-12" and body["letter"]["reference_masked"] == "•••877"
    assert body["situation"]["service"] == "letter"
    ids = [i["id"] for i in body["checklist"]]
    root = f"letter-{body['letter']['id']}"
    assert ids[0] == root and body["checklist"][0]["kind"] == "letter"
    assert body["checklist"][1]["depends_on"] == [root]            # next steps branch off the letter node
    assert body["checklist"][0]["due_label"] == "send by 12 Dec"
    case = clickhouse.get_case(body["case_id"])
    dump = json.dumps(case)
    assert B64[:40] not in dump and "SECRET-PIXELS" not in dump and "image" not in case
    assert "AZ-2026-998877" not in dump
    # the store (Redis/SQLite) holds no copy either
    conn = store._conn()
    assert not any(B64[:40] in (v or "") for (v,) in conn.execute("SELECT v FROM kv").fetchall())
    assert gem.calls[0]["mime"] == "image/jpeg"
    # the new case joins "My cases" with the owner token
    lk = client.post("/api/cases/lookup", json={"cases": [{"case_id": body["case_id"], "token": body["owner_token"]}]})
    assert lk.json()["cases"][0]["service"] == "letter"


def test_letter_inside_a_case_adds_a_branch(client, gem):
    a = client.post("/api/ask", json={"message": "I moved from Bonn to Berlin. How do I register?"}).json()
    before = len(a["checklist"])
    r = post(client, case_id=a["case_id"], headers={"Authorization": f"Bearer {a['owner_token']}"})
    assert r.status_code == 200, r.text
    b = r.json()
    assert not b["new_case"] and b["case_id"] == a["case_id"]
    assert len(b["checklist"]) == before + 3
    case = clickhouse.get_case(a["case_id"])
    assert len(case["letters"]) == 1 and len(case["checklist"]) == before + 3
    assert b["sms"]["confirmation"] == "no_phone" and not case["reminders"]


def test_inside_a_case_needs_proof(client, gem):
    a = client.post("/api/ask", json={"message": "I moved from Bonn to Berlin. How do I register?"}).json()
    assert post(client, case_id=a["case_id"]).status_code == 401
    other = auth.issue_owner("someoneelse")
    assert post(client, case_id=a["case_id"], headers={"Authorization": f"Bearer {other}"}).status_code == 401


def _phone_case(client, verified: bool):
    a = client.post("/api/ask", json={"message": "I moved from Bonn to Berlin. How do I register?"}).json()
    clickhouse.update_case(a["case_id"], phone="+4915100000099", phone_verified=verified, reminders=[])
    return a["case_id"]


def test_verified_phone_gets_reminders_and_one_confirmation(client, gem, monkeypatch):
    sent = []
    monkeypatch.setattr(vonage, "send_sms", lambda phone, text: sent.append(text) or True)
    gem.over = {"deadline_date": "2099-12-12"}
    cid = _phone_case(client, True)
    r = post(client, case_id=cid, headers={"Authorization": f"Bearer {auth.issue(cid)}"})
    assert r.status_code == 200, r.text
    assert r.json()["sms"] == {"confirmation": "sent", "reminders": 2}
    assert sent == ["BureauCat: Got it: reply by 12 Dec. We'll remind you 3 days and 1 day before."]
    rem = clickhouse.get_case(cid)["reminders"]
    assert [x["send_at"][:10] for x in rem] == ["2099-12-09", "2099-12-11"]
    # the worker's query picks them up when due
    due = clickhouse.get_due_reminders(datetime(2099, 12, 9, 9, 30, tzinfo=timezone.utc).isoformat())
    assert any("deadline in 3 days" in d["text"] for d in due if d["case_id"] == cid)


def test_unverified_phone_never_gets_an_sms(client, gem, monkeypatch):
    sent = []
    monkeypatch.setattr(vonage, "send_sms", lambda phone, text: sent.append(text) or True)
    cid = _phone_case(client, False)
    # a phone-bound case needs the SMS token (the owner token is not enough)
    r = post(client, case_id=cid, headers={"Authorization": f"Bearer {auth.issue(cid)}"})
    assert r.status_code == 200
    assert r.json()["sms"]["confirmation"] == "not_verified" and not sent
    assert not clickhouse.get_case(cid)["reminders"]


def test_confirmation_sms_is_rate_limited_per_case(client, gem, monkeypatch):
    sent = []
    monkeypatch.setattr(vonage, "send_sms", lambda phone, text: sent.append(text) or True)
    gem.over = {"deadline_date": "2099-12-12"}
    cid = _phone_case(client, True)
    h = {"Authorization": f"Bearer {auth.issue(cid)}"}
    results = [post(client, case_id=cid, headers=h).json()["sms"]["confirmation"] for _ in range(4)]
    assert results == ["sent", "sent", "sent", "rate_limited"] and len(sent) == 3


def test_reminders_skip_past_dates():
    rec = letters.build_letter(fake_extract(deadline_date="2026-12-12"))
    now = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
    rem = letters.reminders_for(rec, now=now)
    assert [r["send_at"][:10] for r in rem] == ["2026-12-11"]


def test_flag_off_is_a_planned_503(client, gem, tmp_path):
    live_config.path().write_text(json.dumps({"flags": {"snap_letter": False}}))
    live_config.reset_cache()
    r = post(client)
    assert r.status_code == 503 and "turned off" in r.json()["detail"]
    assert client.get("/api/config").json()["flags"]["snap_letter"] is False
    assert not gem.calls


def test_size_cap_and_file_type(client, gem):
    big = base64.b64encode(b"\xff\xd8\xff" + b"0" * (6 * 1024 * 1024 + 10)).decode()
    assert client.post("/api/letters", json={"image": big, "mime": "image/jpeg"}).status_code == 413
    gif = base64.b64encode(b"GIF89a" + b"0" * 400).decode()
    assert client.post("/api/letters", json={"image": gif, "mime": "image/jpeg"}).status_code == 415
    assert client.post("/api/letters", json={"image": "!!!" * 50, "mime": "image/jpeg"}).status_code in (400, 422)
    pdf = base64.b64encode(PDF).decode()
    assert client.post("/api/letters", json={"image": pdf, "mime": "application/pdf"}).status_code == 200
    assert not any(c["bytes"] > 7 * 1024 * 1024 for c in gem.calls)


def test_guard_body_cap_and_rate_limit():
    from app import guard
    assert guard._max_body("/api/letters") > 8 * 1024 * 1024
    assert guard._extra_bucket("/api/letters") == ("letter", 6, 40)
    ip = "203.0.113.9"
    results = [guard.check_rate(ip, bucket="letter", limits=(6, 40)) for _ in range(7)]
    assert results[:6] == [None] * 6 and results[6] is not None


def test_not_a_letter_is_a_friendly_422(client, gem):
    gem.over = {"is_letter": False}
    r = post(client)
    assert r.status_code == 422 and "letter" in r.json()["detail"]


def test_stub_extract_without_key(client, monkeypatch):
    monkeypatch.setattr(letters, "find_sources", lambda x, relative: ([], None))
    r = post(client)
    assert r.status_code == 200
    assert r.json()["mode"]["gemini"].startswith("stub") and r.json()["stub"] is True


def test_office_sources_prefer_service_pages(monkeypatch):
    from app.integrations.tavily import Page
    pages = [Page(title=t, url=u, content="", as_of="2026-11-29") for t, u in (
        ("Press", "https://www.rundfunkbeitrag.de/presse/pressearchiv/x"),
        ("Fact sheet", "https://www.rundfunkbeitrag.de/assets/faktenblatt.pdf"),
        ("Pay", "https://www.rundfunkbeitrag.de/buergerinnen_und_buerger/zahlung/index_ger.html"))]
    monkeypatch.setattr(letters.tavily, "search_official", lambda q, max_results=5: pages)
    out = letters._office_sources(fake_extract(sender_office="Beitragsservice"))
    assert [s.title for s in out] == ["Pay", "Fact sheet"]

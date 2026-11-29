"""The person's time frame (app/timeline.py + PATCH /api/cases/{id}/timeline): arrival day -> real dates for the
steps that depend on it (registration 14 days after, visa / entry by the arrival day) and the SMS reminders."""

from datetime import date, datetime, timezone

import pytest

from app import timeline
from app.integrations import vonage

TODAY = date(2026, 11, 29)
NOW = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)

STUDENT = [   # the kind of "other" case that had no dates at all: student moving from Russia to Dortmund
    {"id": "visa", "title": "Apply for a student visa", "detail": "Apply through the German mission before entering.",
     "due": None, "due_label": "now"},
    {"id": "landlord_conf", "title": "Obtain landlord confirmation", "detail": "", "due": None, "due_label": "now"},
    {"id": "address", "title": "Register your address in Dortmund", "detail": "", "due": None,
     "due_label": "within 14 days"},
    {"id": "permit", "title": "Apply for a student residence permit", "detail": "", "due": None, "due_label": "now"},
]


def test_kinds():
    assert [timeline.kind(i) for i in STUDENT] == ["before", "landlord", "register", None]
    assert timeline.kind({"id": "register", "title": "Anything"}) == "register"
    assert timeline.kind({"id": "x", "title": "Anmeldung beim Bürgeramt"}) == "register"
    assert timeline.kind({"id": "x", "title": "Open a blocked account (Sperrkonto)"}) == "before"
    assert timeline.kind({"id": "bring", "title": "Bring passport/ID, the form and the landlord confirmation"}) is None
    assert timeline.kind({"id": "x", "title": "Bring the landlord confirmation"}) is None


def test_arrival_in_eight_months_dates_the_steps():
    arrival = date(2027, 7, 29)
    out = timeline.retime(STUDENT, arrival, TODAY)
    by = {i["id"]: i for i in out}
    assert by["visa"]["due"] == "2027-07-29"                       # before entering: by the arrival day
    assert by["address"]["due"] == "2027-08-12"                    # 14 days after moving in (BMG § 17)
    assert by["landlord_conf"]["due"] == "2027-08-12"
    assert by["permit"]["due"] is None and by["permit"]["due_label"] == "now"   # no rule: unchanged
    assert by["address"]["due_label"] and "12" in by["address"]["due_label"]
    assert STUDENT[0]["due"] is None, "input is not modified"


def test_already_here_counts_from_today_and_leaves_visa_alone():
    by = {i["id"]: i for i in timeline.retime(STUDENT, None, TODAY)}
    assert by["address"]["due"] == "2026-12-13"
    assert by["visa"]["due"] is None


def test_parse_arrival_window():
    assert timeline.parse_arrival(None, TODAY) is None and timeline.parse_arrival("", TODAY) is None
    assert timeline.parse_arrival("2027-07-29", TODAY) == date(2027, 7, 29)
    for bad in ("2031-01-01", "2024-01-01", "2027-02-30"):
        with pytest.raises(ValueError):
            timeline.parse_arrival(bad, TODAY)


def test_reminders_follow_the_new_dates():
    checklist = timeline.retime(STUDENT, date(2027, 7, 29), TODAY)
    old = [{"send_at": "2026-12-10T08:00:00+00:00", "text": "3 days left to register", "status": "scheduled"},
           {"send_at": "2026-11-01T08:00:00+00:00", "text": "old", "status": "sent"}]
    rem = timeline.plan_reminders(checklist, old, NOW)
    assert rem[0]["status"] == "sent", "history is kept"
    sched = [r for r in rem if r["status"] == "scheduled"]
    assert [r["send_at"][:10] for r in sched] == ["2027-06-29", "2027-07-26", "2027-08-09"]
    assert "30 days until you arrive" in sched[0]["text"] and sched[2]["text"] == "3 days left to register"
    assert all(r["send_at"] > NOW.isoformat() for r in sched)


def test_no_reminders_in_the_past():
    checklist = timeline.retime(STUDENT, None, date(2026, 11, 20))   # deadline 4 Dec
    rem = timeline.plan_reminders(checklist, [], datetime(2026, 12, 3, tzinfo=timezone.utc))
    assert rem == []


# ---------------------------------------------------------------- endpoint

def _verified_case(client):
    ask = {"message": "I moved from Bonn to Berlin. How do I register?"}
    case_id = client.post("/api/ask", json=ask).json()["case_id"]
    start = {"case_id": case_id, "username": "tl_tester", "password": "long-password-1", "phone": "+4915100000077"}
    rid = client.post("/api/verify/start", json=start).json()["request_id"]
    token = client.post("/api/verify/check", json={"request_id": rid, "code": vonage.STUB_CODE}).json()["token"]
    return case_id, {"Authorization": f"Bearer {token}"}


def test_timeline_needs_the_sms_token(client):
    case_id, _ = _verified_case(client)
    assert client.patch(f"/api/cases/{case_id}/timeline", json={"move_in_date": None}).status_code == 401


def test_timeline_sets_arrival_dates_and_reminders(client):
    case_id, h = _verified_case(client)
    arrival = date.today().replace(day=1)
    arrival = date(arrival.year + 1, arrival.month, 1)
    r = client.patch(f"/api/cases/{case_id}/timeline", headers=h, json={"move_in_date": arrival.isoformat()})
    assert r.status_code == 200
    page = r.json()
    assert page["situation"]["move_in_date"] == arrival.isoformat()
    reg = next(i for i in page["checklist"] if i["id"] == "register")
    assert date.fromisoformat(reg["due"]) == date.fromordinal(arrival.toordinal() + 14)
    assert any(x["status"] == "scheduled" and x["send_at"][:10] > date.today().isoformat() for x in page["reminders"])
    # back to "already here"
    page = client.patch(f"/api/cases/{case_id}/timeline", headers=h, json={"move_in_date": None}).json()
    assert page["situation"]["move_in_date"] is None


def test_timeline_rejects_bad_dates(client):
    case_id, h = _verified_case(client)
    for bad in ("2099-01-01", "29.11.2026"):
        assert client.patch(f"/api/cases/{case_id}/timeline", headers=h, json={"move_in_date": bad}).status_code == 422


# ---------------------------------------------------------------- newborn: dates from the birthday (#11)
NEWBORN = [{"id": i, "title": t, "due": None, "due_label": "now"} for i, t in (
    ("birth_certificate", "Получение свидетельства о рождении (Geburtsurkunde)"),
    ("kindergeld_prep", "Подготовка документов для Kindergeld"),
    ("kindergeld_apply", "Подача заявления на Kindergeld в Familienkasse"),
    ("elterngeld_apply", "Apply for Elterngeld at the Elterngeldstelle"))]


def test_birth_deadlines_follow_the_verified_rules():
    d = timeline.birth_deadlines(date(2026, 11, 15))
    assert d["birth_registration"] == date(2026, 11, 22)    # Standesamt within one week
    assert d["elterngeld"] == date(2027, 3, 14)             # before the 4th month of life ends (§ 7 BEEG)
    assert d["kindergeld"] == date(2027, 5, 31)             # end of the 6th month after the birth month
    assert timeline.birth_deadlines(date(2026, 8, 31))["kindergeld"] == date(2027, 2, 28)


def test_retime_birth_dates_only_the_application_steps():
    by = {i["id"]: i for i in timeline.retime_birth(NEWBORN, date(2026, 11, 15), "ru")}
    assert by["birth_certificate"]["due"] == "2026-11-22"
    assert by["kindergeld_prep"]["due"] is None                 # preparing is not the deadline
    assert by["kindergeld_apply"]["due"] == "2027-05-31"
    assert by["elterngeld_apply"]["due"] == "2027-03-14"


def test_timeline_accepts_a_birthday(client):
    ask = {"message": "I just had a baby and want to apply for child benefit."}
    case_id = client.post("/api/ask", json=ask).json()["case_id"]
    start = {"case_id": case_id, "username": "baby_tester", "password": "long-password-1", "phone": "+4915100000077"}
    rid = client.post("/api/verify/start", json=start).json()["request_id"]
    token = client.post("/api/verify/check", json={"request_id": rid, "code": vonage.STUB_CODE}).json()["token"]
    h = {"Authorization": f"Bearer {token}"}
    born = date.today().isoformat()
    page = client.patch(f"/api/cases/{case_id}/timeline", headers=h, json={"birth_date": born}).json()
    assert page["situation"]["birth_date"] == born
    old = client.patch(f"/api/cases/{case_id}/timeline", headers=h, json={"birth_date": "2020-01-01"})
    assert old.status_code == 422

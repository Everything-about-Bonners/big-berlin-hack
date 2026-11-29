"""web/casepage.js (case page "where am I" view): pure helpers run in Node with the real buildSteps from path.js,
plus static checks that case.html keeps the ids app.js needs and loads the scripts in the right order."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
node = pytest.mark.skipif(NODE is None, reason="node not installed")

CASE = {
    "situation": {"service": "anmeldung", "from_city": "Bonn", "to_city": "Berlin", "people": 1},
    "form_id": "berlin-anmeldung",
    "checklist": [
        {"id": "register", "title": "Register your new address", "due": "2026-12-13", "due_label": "by 13 Dec",
         "documents": [], "depends_on": []},
        {"id": "landlord", "title": "Ask your landlord for the move-in confirmation", "due": "2026-12-13",
         "due_label": "by 13 Dec", "documents": [], "depends_on": []},
        {"id": "appointment", "title": "Book a Bürgeramt appointment", "due": None, "due_label": "now",
         "documents": [], "depends_on": []},
        {"id": "bring", "title": "Bring passport/ID, the form and the landlord confirmation", "due": None,
         "due_label": "on the day", "documents": ["Passport or ID card", "Signed registration form",
                                                 "Landlord confirmation"], "depends_on": ["landlord", "appointment"]},
    ],
    "preview": {"fields": [{"status": "filled"}] * 3 + [{"status": "missing"}] * 2 + [{"status": "secure_link"}]},
}


def run(expr: str):
    script = (
        f"const P = require({json.dumps(str(ROOT / 'web' / 'path.js'))});"
        f"const C = require({json.dumps(str(ROOT / 'web' / 'casepage.js'))});"
        f"const CASE = {json.dumps(CASE)};"
        "const TODAY = new Date(2026, 10, 29);"
        f"process.stdout.write(JSON.stringify((() => {{ {expr} }})()));"
    )
    return json.loads(subprocess.run([NODE, "-e", script], capture_output=True, text=True, check=True).stdout)


@node
def test_days_and_words():
    r = run("""return [C.cpDaysUntil('2026-12-13', TODAY), C.cpDaysUntil('2026-11-28', TODAY),
                       C.cpDaysUntil(null, TODAY),
                       C.cpWhen(14), C.cpWhen(1), C.cpWhen(0), C.cpWhen(-2), C.cpWhen(-1)];""")
    assert r == [14, -1, None, "in 14 days", "tomorrow", "today", "2 days overdue", "1 day overdue"]


@node
def test_status_matches_the_main_map():
    assert run("return [0, 1, 2, 3].map((i) => C.cpStatus(i, 2));") == ["done", "done", "cur", "up"]


@node
def test_model_follows_the_map_position():
    r = run("""const steps = P.buildSteps(CASE); const m = C.cpModel(CASE, steps, 3, TODAY);
               return {total: m.total, done: m.done, now: m.current.n.id, next: m.next && m.next.item.id,
                       days: m.next && m.next.days, papers: m.papers.map((p) => p.name), form: m.form,
                       endItems: m.steps.find((s) => s.n.id === 'end').items.map((i) => i.id)};""")
    assert r["total"] == 8 and r["done"] == 3
    assert r["now"] == "form"
    # "register" is folded into the form chain on the map: its legal deadline stays on the goal and stays visible
    assert "register" in r["endItems"]
    assert r["next"] == "register" and r["days"] == 14
    assert r["papers"] == ["Passport or ID card", "Signed registration form", "Landlord confirmation"]
    assert r["form"] == {"total": 6, "filled": 3, "missing": 2, "secure": 1, "signature": 0}


@node
def test_done_step_deadline_is_not_the_next_one():
    r = run("""const c = {...CASE, checklist: CASE.checklist.filter((i) => i.id !== 'register')};
               const m = C.cpModel(c, P.buildSteps(c), 3, TODAY); return m.next;""")
    assert r is None   # the landlord step (13 Dec) is done at position 3


@node
def test_overdue_deadlines_are_flagged():
    r = run("""const m = C.cpModel(CASE, P.buildSteps(CASE), 1, new Date(2026, 11, 20));
               return [m.next, m.overdue.map((d) => d.item.id).sort()];""")
    assert r == [None, ["landlord", "register"]]


@node
def test_wrap_keeps_words_and_limits_lines():
    r = run("return [C.cpWrap('Ask your landlord for the move-in confirmation', 18, 3), C.cpWrap('a b', 18, 3),"
            " C.cpWrap('one two three four five six seven eight nine ten', 9, 2)];")
    assert r[0] == ["Ask your landlord", "for the move-in", "confirmation"]
    assert r[1] == ["a b"]
    assert len(r[2]) == 2 and r[2][1].endswith("…")


def test_case_html_keeps_app_js_ids_and_script_order():
    html = (ROOT / "web" / "case.html").read_text(encoding="utf-8")
    for i in ("case-lock", "case-content", "case-situation", "case-reminders", "case-preview", "case-pdf-link",
              "case-appt-link", "case-official-pdf-btn", "case-official-docs", "case-next-steps", "case-secure-form",
              "case-save-status", "case-qa-form", "case-qa-history", "case-print-checklist-btn",
              "case-status-summary",
              "cp-map", "cp-glance", "cp-stand", "cp-timeline", "cp-steps", "cp-papers"):
        assert f'id="{i}"' in html, i
    order = [html.index(f'src="{s}"') for s in ("cases.js", "app.js", "path.js", "casepage.js")]
    assert order == sorted(order)
    assert html.index('href="style.css"') < html.index('href="case.css"')   # case.css undoes style.css globals


def test_case_form_status_summary():
    html = (ROOT / "web" / "case.html").read_text(encoding="utf-8")
    assert 'id="case-status-summary"' in html
    assert html.index('id="case-status-summary"') < html.index('id="case-preview"')

    app_js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    assert "case-status-summary" in app_js
    assert "wait for secure link" in app_js
    assert "need your signature" in app_js

    casepage_js = (ROOT / "web" / "casepage.js").read_text(encoding="utf-8")
    assert "case-status-summary" in casepage_js
    assert "wait for secure link" in casepage_js
    assert "need your signature" in casepage_js


@node
def test_calendar_counts_working_days_and_marks_the_deadline():
    # Sun 29 Nov 2026, deadline in 14 days (Sun 13 Dec), SMS reminder on Thu 10 Dec
    r = run("""const cal = C.cpCalendar(TODAY, 14, ['2026-12-10T10:00:00+01:00']);
               const days = cal.weeks.flat().filter(Boolean);
               return {weeks: cal.weeks.length, first: cal.weeks[0].map((d) => d && d.day), working: cal.working,
                       deadline: days.filter((d) => d.deadline).map((d) => d.iso),
                       reminder: days.filter((d) => d.reminder).map((d) => d.iso),
                       today: days.filter((d) => d.today).map((d) => [d.iso, d.weekend])};""")
    assert r["first"] == [None, None, None, None, None, None, 29]     # Monday-first week, today is a Sunday
    assert r["weeks"] == 3
    assert r["working"] == 10                                          # Mon 30 Nov .. Fri 11 Dec
    assert r["deadline"] == ["2026-12-13"] and r["reminder"] == ["2026-12-10"]
    assert r["today"] == [["2026-11-29", True]]


@node
def test_calendar_is_capped_and_works_without_a_deadline():
    r = run("""const a = C.cpCalendar(TODAY, 90); const b = C.cpCalendar(TODAY, null);
               return [a.capped, a.weeks.flat().filter(Boolean).length, b.capped, b.weeks.flat().filter(Boolean).length,
                       b.weeks.flat().some((d) => d && d.deadline)];""")
    assert r == [True, 42, False, 14, False]


@node
def test_areas_share_one_percent_scale():
    r = run("""const m = C.cpModel(CASE, P.buildSteps(CASE), 3, TODAY); return C.cpAreas(m);""")
    by = {a["key"]: a for a in r}
    assert by["steps"]["done"] == 3 and by["steps"]["total"] == 8 and by["steps"]["pct"] == 38
    assert by["papers"] == {"key": "papers", "label": "Papers ready", "done": 0, "total": 3, "pct": 0}
    assert by["fields"]["total"] == 5 and by["fields"]["done"] == 3     # secure fields are counted apart
    assert "sign" not in by                                              # no signature field in this case
    assert all(0 <= a["pct"] <= 100 for a in r)


def test_case_page_api_has_form_id_and_progress(client):
    from app.integrations import vonage

    ask = {"message": "I moved from Bonn to Berlin. How do I register?"}
    case_id = client.post("/api/ask", json=ask).json()["case_id"]
    start = {"case_id": case_id, "username": "page_tester", "password": "long-password-1", "phone": "+4915100000077"}
    rid = client.post("/api/verify/start", json=start).json()["request_id"]
    token = client.post("/api/verify/check", json={"request_id": rid, "code": vonage.STUB_CODE}).json()["token"]
    page = client.get(f"/api/cases/{case_id}", headers={"Authorization": f"Bearer {token}"}).json()
    assert page["form_id"] == "berlin-anmeldung"          # known before the form was first saved
    assert page["preview"] is None
    assert page["progress"]["total"] >= 1 and "done" in page["progress"]["label"]


@node
def test_add_months_clamps_to_month_end():
    r = run("return [C.cpAddMonths(TODAY, 8), C.cpAddMonths(new Date(2026, 0, 31), 1), C.cpAddMonths(TODAY, -12)];")
    assert r == ["2027-07-29", "2026-02-28", "2025-11-29"]


@node
def test_months_view_places_arrival_and_deadlines():
    r = run("""return C.cpMonths(TODAY, [{iso: '2027-07-29', kind: 'arrival', title: 'You arrive'},
                                       {iso: '2027-08-12', kind: 'deadline', title: 'Register'},
                                       {iso: '2027-06-29T08:00:00+00:00', kind: 'sms', title: 'SMS'},
                                       {iso: '2020-01-01', kind: 'deadline', title: 'past, ignored'}]);""")
    assert len(r) == 10 and r[0]["now"] and (r[0]["y"], r[0]["m"]) == (2026, 10)   # Nov 2026 .. Aug 2027
    by = {(mo["y"], mo["m"]): [(x["kind"], x["day"]) for x in mo["marks"]] for mo in r}
    assert by[(2027, 6)] == [("arrival", 29)] and by[(2027, 7)] == [("deadline", 12)] and by[(2027, 5)] == [("sms", 29)]
    assert sum(len(mo["marks"]) for mo in r) == 3


@node
def test_months_view_has_one_mark_per_day():
    r = run("""return C.cpMonths(TODAY, [{iso: '2027-06-12', kind: 'deadline', title: 'A'},
                                       {iso: '2027-06-12', kind: 'deadline', title: 'B'}]).flatMap((m) => m.marks);""")
    assert len(r) == 1 and r[0]["title"] == "A; B"


def test_case_page_words_are_translated_in_every_language():
    """The interface follows the person's language ("Auto"): every visible case-page word has a translation."""
    import re as _re
    words = ["Where you stand", "days left", "Papers to bring", "Steps & deadlines", "When do you arrive or move in?",
             "When was your child born?", "You enter Germany", "Application ready to submit",
             "Your path to Kindergeld and Elterngeld", "I don't know yet", "Try again", "Weekend, offices closed"]
    import html as _html
    web = ROOT / "web"
    src = "".join((web / f).read_text(encoding="utf-8") for f in ("casepage.js", "path.js"))
    pages = _html.unescape("".join((web / f).read_text(encoding="utf-8") for f in ("case.html", "index.html")))
    for w in words:
        assert w in src or w in pages, w
    for f in sorted((ROOT / "web" / "i18n").glob("*.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        missing = [w for w in words if not d.get(w)]
        assert not missing, (f.name, missing)
        assert "Application sent" not in d, f.name                 # the app never sends anything
    assert not _re.search(r'"Application sent"', src)


@node
def test_relative_days_in_the_interface_language():
    r = run("return [C.cpWhen(14), C.cpWhen(14, 'de'), C.cpWhen(1, 'ru'), C.cpWhen(-2, 'en')];")
    assert r[0] == "in 14 days" and r[1] == "in 14 Tagen" and r[2] == "завтра" and r[3] == "2 days overdue"

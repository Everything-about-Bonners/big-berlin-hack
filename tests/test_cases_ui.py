"""web/cases.js helpers ("My cases" list on this device), run in Node, plus static checks of the header/i18n."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
CASES_JS = ROOT / "web" / "cases.js"
node = pytest.mark.skipif(NODE is None, reason="node not installed")


def run(expr: str):
    """Evaluate a JS expression with the cases.js exports in scope (+ a Map-backed localStorage double)."""
    script = (
        f"const C = require({json.dumps(str(CASES_JS))});"
        "const mem = () => { const m = new Map(); return { getItem: (k) => m.has(k) ? m.get(k) : null,"
        " setItem: (k, v) => m.set(k, String(v)), removeItem: (k) => m.delete(k) }; };"
        f"process.stdout.write(JSON.stringify((() => {{ {expr} }})()));"
    )
    out = subprocess.run([NODE, "-e", script], capture_output=True, text=True, check=True).stdout
    return json.loads(out)


@node
def test_list_survives_in_storage_newest_first():
    r = run("""
      const s = mem();
      let l = C.upsertCase([], {id: 'a', ownerToken: 'ta', goal: 'Anmeldung', created: '2026-11-29T01:00:00Z'});
      l = C.upsertCase(l, {id: 'b', ownerToken: 'tb', goal: 'Kindergeld', created: '2026-11-29T02:00:00Z'});
      C.saveCases(l, s);
      return C.loadCases(s).map((c) => c.id);
    """)
    assert r == ["b", "a"]


@node
def test_upsert_keeps_tokens_and_creation_date():
    r = run("""
      let l = C.upsertCase([], {id: 'a', ownerToken: 'own', goal: 'Anmeldung'}, '2026-11-29T01:00:00Z');
      l = C.upsertCase(l, {id: 'a', smsToken: 'sms', cur: 3, total: 8, goal: undefined}, '2026-11-29T03:00:00Z');
      return l[0];
    """)
    assert r["ownerToken"] == "own" and r["smsToken"] == "sms" and r["goal"] == "Anmeldung"
    assert r["created"] == "2026-11-29T01:00:00Z" and r["updated"] == "2026-11-29T03:00:00Z" and r["cur"] == 3


@node
def test_broken_storage_gives_an_empty_list():
    assert run("const s = mem(); s.setItem(C.CASES_KEY, '{nope'); return C.loadCases(s);") == []
    assert run("const s = mem(); s.setItem(C.CASES_KEY, '[{\"x\":1}, null, {\"id\":\"ok\"}]');"
               " return C.loadCases(s).map((c) => c.id);") == ["ok"]


@node
def test_sms_token_beats_owner_token():
    r = run("return [C.tokenFor({ownerToken: 'o'}), C.tokenFor({ownerToken: 'o', smsToken: 's'}), C.tokenFor({})];")
    assert r == ["o", "s", None]


@node
def test_merge_server_summaries_into_the_device_list():
    r = run("""
      const local = [{id: 'a', ownerToken: 'ta', goal: 'old', created: '2026-11-29T01:00:00Z'},
                     {id: 'gone', ownerToken: 'tg', created: '2026-11-28T01:00:00Z'}];
      const server = [
        {case_id: 'a', goal: 'Register in Berlin', service: 'anmeldung', city: 'Berlin',
         created_at: '2026-11-29T01:00:00Z',
         updated_at: '2026-11-29T04:00:00Z', progress: {done: 2, total: 8}, account: true, phone_bound: false},
        {case_id: 'k', goal: 'Kindergeld', service: 'kindergeld', city: null, created_at: '2026-11-29T02:00:00Z',
         updated_at: '2026-11-29T02:00:00Z', progress: {done: 1, total: 6}, account: true, phone_bound: true}];
      return C.mergeCases(local, server, new Set(['a', 'k']));
    """)
    assert [c["id"] for c in r] == ["k", "a"]                       # 'gone' (token no longer valid) is dropped
    a = r[1]
    assert a["ownerToken"] == "ta" and a["goal"] == "Register in Berlin" and a["cur"] == 2 and a["total"] == 8
    assert r[0]["phoneBound"] is True and "ownerToken" not in r[0]   # known from the account only


@node
def test_merge_without_lookup_keeps_local_cases():
    r = run("return C.mergeCases([{id: 'a', ownerToken: 't'}], []).map((c) => c.id);")
    assert r == ["a"]


@node
def test_progress_and_time_labels():
    r = run("""return [C.progressText({cur: 3, total: 8}), C.progressText({cur: 12, total: 8}), C.progressText({}),
                      C.timeAgo('2026-11-29T01:00:00Z', 'en', Date.parse('2026-11-29T01:05:00Z')),
                      C.timeAgo('2026-11-27T01:00:00Z', 'de', Date.parse('2026-11-29T01:00:00Z')),
                      C.timeAgo('garbage')];""")
    assert r == ["3/8", "8/8", "", "5 minutes ago", "vorgestern", ""]


@node
def test_state_becomes_the_main_pages_saved_case():
    r = run("""
      const st = {case_id: 'k1', situation: {service: 'kindergeld'}, checklist: [{id: 'x'}], form_id: 'f',
        answer: 'Apply at the Familienkasse.', goal: 'Kindergeld', form: {family_name: 'Muster', city: 'Bonn'},
        cur: 4, summary: {goal: 'Kindergeld', progress: {done: 4, total: 7}},
        history: [{role: 'user', text: 'q'}, {role: 'assistant', text: 'a'}]};
      return C.savedFromState(st, {formValues: {city: 'Berlin'}});
    """)
    s = r["saved"]
    assert s["r"]["case_id"] == "k1" and s["cur"] == 4 and s["total"] == 7 and s["goal"] == "Kindergeld"
    assert s["formValues"] == {"family_name": "Muster", "city": "Berlin"}   # this tab's unsent edits win
    assert r["chat"] == [["user", "q"], ["ai", "a"]]


@node
def test_account_session_storage():
    r = run("""const s = mem(); C.saveAccount({username: 'mia', token: 'acct.1.x.mia'}, s);
               const a = C.loadAccount(s); C.saveAccount(null, s); return [a.username, C.loadAccount(s)];""")
    assert r == ["mia", None]


def test_header_says_my_cases_and_new_case():
    index = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    assert 'id="my-cases-btn"' in index and ">My case<" not in index and 'id="my-cases-count"' in index
    assert "New case</button>" in index and ">Start over<" not in index
    assert index.index('src="cases.js"') < index.index('src="path.js"')
    case = (ROOT / "web" / "case.html").read_text(encoding="utf-8")
    assert case.index('src="cases.js"') < case.index('src="app.js"')


def test_new_strings_are_translated_in_every_language():
    js = CASES_JS.read_text(encoding="utf-8")
    must = ["My cases", "New case", "steps done", "Delete", "Log in", "Create account",
            "Delete this case? Its steps, form values and chat are removed. This cannot be undone.",
            "Kept on this device only. Create an account to keep your cases on every device."]
    for s in must:
        assert s in js or s in (ROOT / "web" / "index.html").read_text(encoding="utf-8"), s
    for f in sorted((ROOT / "web" / "i18n").glob("*.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        missing = [s for s in must if not d.get(s)]
        assert not missing, (f.name, missing)

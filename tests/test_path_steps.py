"""web/path.js buildSteps(): the path map derived from an /api/ask response (run in Node)."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


def build(response: dict) -> list[dict]:
    script = f"const {{ buildSteps }} = require({json.dumps(str(ROOT / 'web' / 'path.js'))});" \
             f"process.stdout.write(JSON.stringify(buildSteps({json.dumps(response)})));"
    return json.loads(subprocess.run([NODE, "-e", script], capture_output=True, text=True, check=True).stdout)


def item(id_, title, due_label="now"):
    return {"id": id_, "title": title, "detail": "", "due": None, "due_label": due_label, "sources": []}


ANMELDUNG = {
    "situation": {"service": "anmeldung", "from_city": "Bonn", "to_city": "Berlin"},
    "form_id": "berlin-anmeldung",
    "checklist": [item("register", "Register your new address (Anmeldung)"),
                  item("landlord", "Ask your landlord for the move-in confirmation"),
                  item("passport", "Check your passport or ID"),
                  item("appointment", "Book a Bürgeramt appointment (or call 115)"),
                  item("bring", "Bring passport/ID, the form and the landlord confirmation", "on the day")],
}


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_anmeldung_without_depends_on_keeps_list_order_and_stacks_parallel_documents():
    steps = build(ANMELDUNG)        # an older / cached answer: no depends_on, no documents
    assert [s["id"] for s in steps] == ["goal", "c-landlord", "form", "secure", "review",
                                        "c-appointment", "c-bring", "end"]
    by_id = {s["id"]: s for s in steps}
    # the two consecutive documents fold into ONE stack node (fans out on hover), which feeds the form
    stack = by_id["c-landlord"]
    assert stack["title"] == "Gather documents" and stack["sub"] == "2 papers"
    assert [m["title"] for m in stack["members"]] == ["Ask your landlord for the move-in confirmation",
                                                       "Check your passport or ID"]
    assert by_id["c-landlord"]["title"] == "Gather documents"
    assert by_id["form"]["deps"] == ["c-landlord"]
    assert by_id["form"]["due_label"] == "now"
    assert by_id["form"]["sub"] == "we pre-fill what you told us · now"
    assert by_id["goal"]["sub"] == "Bonn → Berlin"
    assert by_id["end"]["title"] == "Meldebescheinigung"
    assert steps[0]["t"] == 0 and steps[-1]["t"] == 1
    assert all(0 < s["wy"] < 1 and 0 < s["nx"] < 1 for s in steps)
    # narrow strip: consecutive single steps alternate sides (criss-cross), first and goal stay centred
    singles = [s["nx"] for s in steps[2:-1]]                  # form .. bring: one step per row
    assert all(abs(a - b) > 0.3 for a, b in zip(singles, singles[1:], strict=False))
    assert steps[0]["nx"] == steps[-1]["nx"] == 0.5


def linked(id_, title, deps=(), docs=(), due_label="now"):
    return {**item(id_, title, due_label), "depends_on": list(deps), "documents": list(docs)}


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_depends_on_draws_parallel_branches_and_the_form_goes_before_the_application():
    steps = build({"situation": {"service": "kindergeld", "to_city": "Berlin"}, "form_id": "kg1", "checklist": [
        linked("report_birth", "Report the birth to the Standesamt"),
        linked("register", "Register the newborn", ["report_birth"]),
        linked("birth_cert", "Get the birth certificate", ["report_birth"]),
        linked("tax_id", "Get both parents' tax IDs"),
        linked("apply", "Submit the Kindergeld application", ["register", "birth_cert", "tax_id"])]})
    by_id = {s["id"]: s for s in steps}
    assert by_id["c-report_birth"]["t"] == by_id["c-tax_id"]["t"]           # two branches start at once
    assert by_id["c-register"]["t"] == by_id["c-birth_cert"]["t"]
    assert sorted(by_id["form"]["deps"]) == ["c-birth_cert", "c-register", "c-tax_id"]   # branches join
    assert by_id["c-apply"]["deps"] == ["review"]      # implied arrows (register -> apply ...) are dropped
    assert [s["id"] for s in steps][-2:] == ["c-apply", "end"]


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_documents_list_makes_a_stack_and_booking_runs_in_parallel():
    steps = build({"situation": {"service": "anmeldung", "to_city": "Berlin"}, "form_id": "berlin-anmeldung",
                   "checklist": [linked("landlord", "Ask your landlord for the move-in confirmation"),
                                 linked("appointment", "Book a Bürgeramt appointment"),
                                 linked("bring", "Bring your papers", ["landlord", "appointment"],
                                        ["Passport or ID card", "Signed registration form", "Landlord confirmation"],
                                        "on the day")]})
    by_id = {s["id"]: s for s in steps}
    assert by_id["c-landlord"]["t"] == by_id["c-appointment"]["t"]           # booking is not after the form
    assert [m["title"] for m in by_id["c-bring"]["members"]] == ["Passport or ID card", "Signed registration form",
                                                                  "Landlord confirmation"]
    assert by_id["c-bring"]["deps"] == ["review"]                            # papers after signing
    # the single step after a parallel row is centred in the strip, not stacked on a branch's label
    assert by_id["form"]["nx"] == 0.5


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_no_form_means_no_form_secure_review_steps():
    steps = build({"situation": {"service": "other"}, "form_id": "not-supported",
                   "checklist": [item("a", "Call the Finanzamt")]})
    assert [s["id"] for s in steps] == ["goal", "c-a", "end"]


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_has_agreed_to_terms_and_set_agreed_to_terms():
    path_js = json.dumps(str(ROOT / "web" / "path.js"))
    script = f"""
    const store = new Map();
    global.localStorage = {{
      getItem: (k) => store.get(k) ?? null,
      setItem: (k, v) => store.set(k, String(v)),
      removeItem: (k) => store.delete(k)
    }};
    const {{ hasAgreedToTerms, setAgreedToTerms }} = require({path_js});
    const results = [];
    results.push(hasAgreedToTerms());
    setAgreedToTerms(true);
    results.push(hasAgreedToTerms());
    setAgreedToTerms(false);
    results.push(hasAgreedToTerms());
    global.localStorage.setItem('bc-agreed', '1');
    results.push(hasAgreedToTerms());
    setAgreedToTerms(false);
    global.localStorage.setItem('bureaucat:agreed', 'true');
    results.push(hasAgreedToTerms());
    process.stdout.write(JSON.stringify(results));
    """
    res = json.loads(subprocess.run([NODE, "-e", script], capture_output=True, text=True, check=True).stdout)
    assert res == [False, True, False, True, True]


def test_agree_continue_button_wiring_in_path_js():
    path_js = (ROOT / "web" / "path.js").read_text(encoding="utf-8")
    assert "setAgreedToTerms(true)" in path_js
    assert "hasAgreedToTerms()" in path_js
    assert 'const agreeStep = $("step-agree");' in path_js
    assert 'new URLSearchParams(window.location.search).has("reset_terms")' in path_js
    assert 'pills?.addEventListener("click"' in path_js
    assert "setAgreedToTerms(false)" in path_js


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_agreement_storage_helpers():
    path_js = json.dumps(str(ROOT / "web" / "path.js"))
    script = (
        f"const pathMod = require({path_js});\n"
        "const { hasAgreed, setAgreed, resetAgreed, hasAgreedToTerms, setAgreedToTerms } = pathMod;\n"
        "const store = {};\n"
        "const mockStorage = {\n"
        "  getItem: (k) => store[k] ?? null,\n"
        "  setItem: (k, v) => { store[k] = String(v); },\n"
        "  removeItem: (k) => { delete store[k]; },\n"
        "};\n"
        "const initial = hasAgreed(mockStorage);\n"
        "setAgreed(mockStorage);\n"
        "const afterSet = hasAgreed(mockStorage);\n"
        "resetAgreed(mockStorage);\n"
        "const afterReset = hasAgreed(mockStorage);\n"
        "const brokenStorage = { getItem: () => { throw new Error('storage disabled'); } };\n"
        "const safeOnDisabled = hasAgreed(brokenStorage);\n"
        "setAgreedToTerms(true, mockStorage);\n"
        "const afterSetToTerms = hasAgreedToTerms(mockStorage);\n"
        "setAgreedToTerms(false, mockStorage);\n"
        "const afterUnsetToTerms = hasAgreedToTerms(mockStorage);\n"
        "const payload = { initial, afterSet, afterReset, safeOnDisabled, afterSetToTerms, afterUnsetToTerms };\n"
        "process.stdout.write(JSON.stringify(payload));\n"
    )
    result = json.loads(subprocess.run([NODE, "-e", script], capture_output=True, text=True, check=True).stdout)
    assert result == {
        "initial": False,
        "afterSet": True,
        "afterReset": False,
        "safeOnDisabled": False,
        "afterSetToTerms": True,
        "afterUnsetToTerms": False,
    }



def node_call(expr: str):
    script = f"const m = require({json.dumps(str(ROOT / 'web' / 'path.js'))});" \
             f"process.stdout.write(JSON.stringify({expr}));"
    return json.loads(subprocess.run([NODE, "-e", script], capture_output=True, text=True, check=True).stdout)


def act(kind, step):
    return {"kind": kind, "label": kind, "value": "x", "step": step, "source": {"url": "https://berlin.de/"}}


DIRECT = [act("online_service", "register"), act("account", "account"), act("booking", "appointment"),
          act("phone", "appointment")]


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_actions_for_maps_steps_to_nodes():
    got = node_call(f"m.actionsFor(m.buildSteps({json.dumps(ANMELDUNG)}), {json.dumps(DIRECT)})")
    assert {k: [a["kind"] for a in v] for k, v in got.items()} == {
        "form": ["online_service", "account"], "c-appointment": ["booking", "phone"]}


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_actions_for_without_form_or_appointment_uses_first_step():
    no_form = {**ANMELDUNG, "form_id": None,
               "checklist": [item("register", "Register your address"), item("bring", "Bring your passport")]}
    got = node_call(f"m.actionsFor(m.buildSteps({json.dumps(no_form)}), {json.dumps(DIRECT)})")
    assert list(got) == ["c-register"] and len(got["c-register"]) == 4          # nothing lost
    assert node_call("m.actionsFor([], [])") == {}


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_tel_href():
    assert node_call('["(030) 115", "+49 40 4279-09867", "0341 115"].map(m.telHref)') == \
        ["tel:030115", "tel:+494042790986" + "7", "tel:0341115"]


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_parallel_action_steps_with_papers_stay_separate_branches():
    # Shape of a live answer (29 Nov): two independent actions, each listing papers, must not fold into one stack.
    steps = build({"situation": {"service": "kindergeld", "to_city": "Berlin"}, "form_id": "kg1", "checklist": [
        linked("register", "Register address at the Bürgeramt", [],
               ["Anmelde-Formular", "Wohnungsgeberbestätigung", "Passport or ID card"]),
        linked("report_birth", "Report the birth to the Standesamt", [], ["Geburtsbescheinigung"]),
        linked("apply_kindergeld", "Apply for Kindergeld", ["report_birth"],
               ["Antrag auf Kindergeld (KG 1)", "Anlage Kind", "Geburtsurkunde"])]})
    by_id = {s["id"]: s for s in steps}
    assert by_id["c-register"]["t"] == by_id["c-report_birth"]["t"]          # two branches
    assert len(by_id["c-register"]["members"]) == 3                          # its own papers fan-out
    assert "members" not in by_id["c-report_birth"]                          # 1 paper: no stack
    assert sorted(by_id["form"]["deps"]) == ["c-register", "c-report_birth"]  # branches join at the form


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_parallel_paths_do_not_criss_cross():
    # Live shape (29 Nov): birth -> tax id and landlord -> register run side by side; the list order alone
    # would put "register" above "tax id" and cross the two paths.
    steps = build({"situation": {"service": "kindergeld", "to_city": "Berlin"}, "form_id": "kg1", "checklist": [
        linked("register_birth", "Register the birth with the Standesamt"),
        linked("landlord", "Obtain the landlord confirmation"),
        linked("register", "Register your household address at the Bürgeramt", ["landlord"]),
        linked("tax_id", "Wait for the child's tax identification number", ["register_birth"]),
        linked("apply", "Apply for Kindergeld", ["register", "tax_id"])]})
    y = {s["id"]: s["wy"] for s in steps}
    x = {s["id"]: s["nx"] for s in steps}
    assert (y["c-register_birth"] < y["c-landlord"]) == (y["c-tax_id"] < y["c-register"])   # same order: no cross
    assert (x["c-register_birth"] < x["c-landlord"]) == (x["c-tax_id"] < x["c-register"])
    tn = {s["id"]: s["tn"] for s in steps}
    assert tn["c-tax_id"] - tn["c-register_birth"] > tn["review"] - tn["secure"]   # more room below parallel rows


def test_single_step_above_a_parallel_row_is_centred_in_the_strip():
    # Live shape (29 Nov): one step, then two parallel ones; at 0.28 its label sat on the left branch below.
    steps = build({"situation": {"service": "kindergeld", "to_city": "Berlin"}, "form_id": "kg1", "checklist": [
        linked("gather", "Gather documents"),
        linked("report", "Report the birth", ["gather"]),
        linked("register", "Register your address", ["gather"]),
        linked("apply", "Apply for Kindergeld", ["report", "register"])]})
    x = {s["id"]: s["nx"] for s in steps}
    assert x["c-gather"] == 0.5 and x["c-report"] != 0.5 and x["c-register"] != 0.5

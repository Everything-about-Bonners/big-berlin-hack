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
def test_anmeldung_path_order_types_and_edges():
    steps = build(ANMELDUNG)
    assert [s["id"] for s in steps] == ["goal", "c-landlord", "c-passport", "form", "secure", "review",
                                        "c-appointment", "c-bring", "end"]
    assert [s["type"] for s in steps] == ["step", "document", "document", "form", "secure", "step",
                                          "appointment", "document", "goal"]
    by_id = {s["id"]: s for s in steps}
    # the two documents are parallel: same column, both feed the form
    assert by_id["c-landlord"]["t"] == by_id["c-passport"]["t"]
    assert by_id["form"]["deps"] == ["c-landlord", "c-passport"]
    assert by_id["goal"]["sub"] == "Bonn → Berlin"
    assert by_id["end"]["title"] == "Meldebescheinigung"
    assert steps[0]["t"] == 0 and steps[-1]["t"] == 1
    assert all(0 < s["wy"] < 1 and 0 < s["nx"] < 1 for s in steps)
    # narrow strip: consecutive single steps alternate sides (criss-cross), first and goal stay centred
    singles = [s["nx"] for s in steps[3:-1]]                  # form .. bring: one step per row
    assert all(abs(a - b) > 0.3 for a, b in zip(singles, singles[1:], strict=False))
    assert steps[0]["nx"] == steps[-1]["nx"] == 0.5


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

"""Snap a letter in the browser: the letter branch on the path map (web/path.js buildSteps) and the pure helpers
of web/letters.js (run in Node)."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.test_path_steps import ANMELDUNG, build

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="node not installed")


def letter_items(lid="ab12", submit=True):
    root = {"id": f"letter-{lid}", "title": "Zahlungsaufforderung: Beitragsservice", "detail": "", "due": "2026-12-12",
            "due_label": "pay by 12 Dec", "sources": [], "depends_on": [], "kind": "letter", "letter_id": lid}
    s1 = {"id": f"letter-{lid}-s1", "title": "Submit the documents" if submit else "Pay", "detail": "",
          "due": None, "due_label": "", "sources": [], "depends_on": [root["id"]], "kind": "letter_step"}
    s2 = {**s1, "id": f"letter-{lid}-s2", "title": "Keep the receipt", "depends_on": [s1["id"]]}
    return [root, s1, s2]


def test_letter_is_its_own_branch_from_the_goal_inside_an_anmeldung_case():
    r = {**ANMELDUNG, "checklist": ANMELDUNG["checklist"] + letter_items()}
    steps = {s["id"]: s for s in build(r)}
    assert steps["c-letter-ab12"]["type"] == "letter"
    assert steps["c-letter-ab12"]["deps"] == ["goal"]                  # not after the form chain
    assert steps["c-letter-ab12"]["sub"] == "pay by 12 Dec"            # the deadline chip
    assert steps["c-letter-ab12-s1"]["deps"] == ["c-letter-ab12"]
    assert steps["c-letter-ab12-s2"]["deps"] == ["c-letter-ab12-s1"]
    # a letter step that says "submit" never pulls the form chain behind it
    assert "c-letter-ab12-s1" not in steps["form"]["deps"]
    assert "c-letter-ab12-s2" in steps["end"]["deps"]


def test_letter_only_case():
    r = {"situation": {"service": "letter", "topic": "Letter: Zahlungsaufforderung"}, "form_id": None,
         "checklist": letter_items(submit=False)}
    steps = build(r)
    assert [s["id"] for s in steps] == ["goal", "c-letter-ab12", "c-letter-ab12-s1", "c-letter-ab12-s2", "end"]


def node_eval(expr: str):
    script = f"const L = require({json.dumps(str(ROOT / 'web' / 'letters.js'))});" \
             f"process.stdout.write(JSON.stringify({expr}));"
    return json.loads(subprocess.run([NODE, "-e", script], capture_output=True, text=True, check=True).stdout)


def test_downscale_and_rectangles():
    assert node_eval("L.fitSize(4000, 3000)") == {"w": 1600, "h": 1200}
    assert node_eval("L.fitSize(800, 600)") == {"w": 800, "h": 600}          # never upscaled
    assert node_eval("L.normRect(50, 40, 10, 10, 100, 100)") == {"x": 10, "y": 10, "w": 40, "h": 30}
    assert node_eval("L.normRect(-20, 90, 30, 140, 100, 100)") == {"x": 0, "y": 90, "w": 30, "h": 10}
    assert node_eval("L.normRect(10, 10, 12, 12, 100, 100)") is None          # a tap, not a box

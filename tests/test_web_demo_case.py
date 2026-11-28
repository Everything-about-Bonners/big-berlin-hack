"""The static web/demo_case.json (used by the "Fill demo case" button) must match fixtures/demo_case.json."""

import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app

ROOT = Path(__file__).parent.parent


def _load(rel: str) -> dict:
    data = json.loads((ROOT / rel).read_text())
    data.pop("_note", None)
    return data


def test_web_copy_matches_fixture():
    assert _load("web/demo_case.json") == _load("fixtures/demo_case.json")


def test_demo_case_served_statically():
    res = TestClient(app).get("/demo_case.json")
    assert res.status_code == 200
    assert res.json()["fields"]["family_name"] == "Koval"

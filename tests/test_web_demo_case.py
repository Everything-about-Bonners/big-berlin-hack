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
    assert _load("web/demo_case_kg1.json") == _load("fixtures/demo_case_kg1.json")
    assert _load("web/demo_case_wohngeld.json") == _load("fixtures/demo_case_wohngeld.json")


def test_demo_case_served_statically():
    res = TestClient(app).get("/demo_case.json")
    assert res.status_code == 200
    assert res.json()["fields"]["family_name"] == "Koval"

    res = TestClient(app).get("/demo_case_kg1.json")
    assert res.status_code == 200
    assert res.json()["fields"]["family_name"] == "Koval"

    res = TestClient(app).get("/demo_case_wohngeld.json")
    assert res.status_code == 200
    assert res.json()["fields"]["family_name"] == "Koval"


def test_pdf_loading_elements_and_styles():
    index_html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    assert 'id="pdf-loading"' in index_html
    assert 'id="pdf-frame"' in index_html

    style_css = (ROOT / "web" / "style.css").read_text(encoding="utf-8")
    # Must have high-specificity hidden rule so #pdf-loading hides cleanly
    assert ".pdf-loading.hidden" in style_css or "#pdf-loading.hidden" in style_css
    # Must not define #pdf-loading with display: flex that overrides .hidden
    assert "#pdf-loading, .pdf-loading { display: flex" not in style_css
    assert "#pdf-loading {" not in style_css

    app_js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    # Frame should not be hidden with display:none to avoid PDF plugin load bugs
    assert 'frame.classList.add("hidden")' not in app_js
    # Ensure fallback timeout exists for Chromium/Safari PDF plugin
    assert "setTimeout(hideLoading, 1500)" in app_js


def test_start_over_button_and_reset_behavior():
    index_html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    assert 'id="start-over-btn"' in index_html

    app_js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    assert '$("start-over-btn")' in app_js

    # Verify state resets
    assert "state.caseId = null;" in app_js
    assert "state.token = null;" in app_js
    assert "state.formValues = null;" in app_js
    assert "state.renderSection = null;" in app_js

    # Verify step-secure reset (critical on-stage 2FA demo reset)
    assert '$("verify-start").classList.remove("hidden")' in app_js
    assert '$("verify-check").classList.add("hidden")' in app_js
    assert '$("secure-form").classList.add("hidden")' in app_js
    assert '$("phone").value = ""' in app_js
    assert '$("code").value = ""' in app_js

    # Verify checklist and preview sub-elements reset
    assert '$("case-page-link-wrap").classList.add("hidden")' in app_js
    assert '$("preview").replaceChildren()' in app_js
    assert '$("next-steps").replaceChildren()' in app_js
    assert '$("pdf-frame").removeAttribute("src")' in app_js


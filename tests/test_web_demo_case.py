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
    assert _load("web/demo_case_bank.json") == _load("fixtures/demo_case_bank.json")


def test_demo_case_served_statically():
    res = TestClient(app).get("/demo_case.json")
    assert res.json()["fields"]["family_name"] == "Koval"

    res = TestClient(app).get("/demo_case_kg1.json")
    assert res.json()["fields"]["family_name"] == "Koval"

    res = TestClient(app).get("/demo_case_wohngeld.json")
    assert res.json()["fields"]["family_name"] == "Koval"

    res = TestClient(app).get("/demo_case_bank.json")
    assert res.json()["fields"]["family_name"] == "Koval"


def test_pdf_loading_elements_and_styles():
    index_html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    assert 'id="pdf-loading"' in index_html
    assert 'id="pdf-frame"' in index_html

    for css in ("style.css", "path.css"):
        style_css = (ROOT / "web" / css).read_text(encoding="utf-8")
        # Must have high-specificity hidden rule so #pdf-loading hides cleanly
        assert ".pdf-loading.hidden" in style_css or "#pdf-loading.hidden" in style_css
        # Must not define #pdf-loading with display: flex that overrides .hidden
        assert "#pdf-loading {" not in style_css

    app_js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    # Frame should not be hidden with display:none to avoid PDF plugin load bugs
    assert 'frame.classList.add("hidden")' not in app_js
    # Ensure fallback timeout exists for Chromium/Safari PDF plugin
    assert "setTimeout(hideLoading, 1500)" in app_js


def test_start_over_button_and_reset_behavior():
    """Start over (critical on-stage demo reset) drops the saved case and the unlock token, then reloads:
    a fresh page is the only reset that can't miss a field."""
    index_html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    assert 'id="start-over-btn"' in index_html

    path_js = (ROOT / "web" / "path.js").read_text(encoding="utf-8")
    assert '$("start-over-btn").addEventListener("click", () => restart())' in path_js
    assert "sessionStorage.removeItem(SAVE_KEY)" in path_js
    assert "clearCaseToken(state.caseId)" in path_js
    assert "location.assign(location.pathname)" in path_js


def test_main_page_has_no_emoji_buttons():
    for name in ("index.html", "voice.js"):
        text = (ROOT / "web" / name).read_text(encoding="utf-8")
        assert not any(e in text for e in "🎤🖨🔊⏳🛑"), name


def test_back_to_graphs_buttons():
    """Verify that Back to graphs buttons exist on SMS Verify screens and return to graphs."""
    index_html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    assert 'id="back-to-graphs-start"' in index_html
    assert 'id="back-to-graphs-check"' in index_html
    assert ">Back to graphs<" in index_html

    case_html = (ROOT / "web" / "case.html").read_text(encoding="utf-8")
    assert 'id="case-back-to-graphs-start"' in case_html
    assert 'id="case-back-to-graphs-check"' in case_html
    assert ">Back to graphs<" in case_html

    path_js = (ROOT / "web" / "path.js").read_text(encoding="utf-8")
    assert 'backStart.addEventListener("click", closePane);' in path_js
    assert 'backCheck.addEventListener("click", closePane);' in path_js

    app_js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    assert 'caseBackStart.addEventListener("click", () => { window.location.href = "/"; });' in app_js
    assert 'caseBackCheck.addEventListener("click", () => { window.location.href = "/"; });' in app_js

    for lang in ("de", "uk", "ru", "tr", "ar"):
        i18n = json.loads((ROOT / "web" / "i18n" / f"{lang}.json").read_text(encoding="utf-8"))
        assert "Back to graphs" in i18n


def test_case_html_unlock_form_fields():
    """Verify that case.html has username and password fields to match 2FA unlock requirements."""
    case_html = (ROOT / "web" / "case.html").read_text(encoding="utf-8")
    assert 'id="case-username"' in case_html
    assert 'id="case-password"' in case_html
    assert 'id="case-phone"' in case_html
    assert 'id="btn-case-verify-back"' in case_html

    app_js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    assert 'case-username' in app_js
    assert 'case-password' in app_js
    assert 'btn-case-verify-back' in app_js


def test_case_html_industrial_styling_and_button_text():
    """Verify that case.html links path.css and style.css, and app.js resets button to Create / Log in."""
    case_html = (ROOT / "web" / "case.html").read_text(encoding="utf-8")
    assert '<link rel="stylesheet" href="path.css">' in case_html
    assert '<link rel="stylesheet" href="style.css">' in case_html
    assert case_html.index('href="path.css"') < case_html.index('href="style.css"')
    assert '<header class="bc-header">' in case_html
    assert 'class="bc-brand"' in case_html
    assert 'class="bc-nav"' in case_html
    assert 'id="btn-case-verify-start"' in case_html
    assert '>Create / Log in<' in case_html

    app_js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    assert 'btn.textContent = "Create / Log in";' in app_js


def test_i18n_prefix_translation_does_not_corrupt_ui_strings():
    """Verify that i18n prefix matching handles dynamic prefixes without corrupting English UI sentences."""
    import shutil
    import subprocess

    i18n_code = (ROOT / "web" / "i18n.js").read_text(encoding="utf-8")
    assert "DYNAMIC_PREFIXES" in i18n_code
    assert 'DYNAMIC_PREFIXES.has(k) && t.startsWith(k + " ")' in i18n_code
    assert 'k.endsWith("·")' in i18n_code

    node_bin = shutil.which("node")
    if not node_bin:
        return

    script = """
    const fs = require('fs');
    const path = require('path');
    const dict = JSON.parse(fs.readFileSync(path.join(process.env.ROOT_DIR, 'web/i18n/de.json'), 'utf8'));
    const DYNAMIC_PREFIXES = new Set(['as of', 'First page of']);

    function tr(s) {
      if (!s) return null;
      const t = s.trim();
      if (dict[t]) return s.replace(t, dict[t]);
      for (const k in dict) {
        const isPunctPrefix = (k.endsWith(':') || k.endsWith('(') || k.endsWith('·')) && t.startsWith(k);
        const isDynamicPrefix = DYNAMIC_PREFIXES.has(k) && t.startsWith(k + ' ');
        if (isPunctPrefix || isDynamicPrefix) {
          return s.replace(k, dict[k]);
        }
      }
      return null;
    }

    const checks = [
      ['Due · Tomorrow', 'Fällig · Tomorrow'],
      ['Goal · Anmeldung', 'Ziel · Anmeldung'],
      ['as of 2026-11-20', 'ab 2026-11-20'],
      ['First page of Meldebescheinigung', 'Erste Seite von Meldebescheinigung'],
      ['PDF failed: timeout', 'PDF fehlgeschlagen: timeout'],
      ['Ask your landlord for the move-in confirmation', null],
      ['Ask a question...', null],
      ['Close chat', 'Chat schließen'],
      ['Ask your goal first, then I can answer questions about each step.', null]
    ];

    for (const [input, expected] of checks) {
      const res = tr(input);
      if (res !== expected) {
        console.error(`Mismatch for "${input}": expected "${expected}", got "${res}"`);
        process.exit(1);
      }
    }
    """
    import os
    env = {**os.environ, "ROOT_DIR": str(ROOT)}
    res = subprocess.run([node_bin, "-e", script], capture_output=True, text=True, env=env)
    assert res.returncode == 0, f"Node i18n verification failed: {res.stderr}"


def test_bc_append_handles_primitives_and_nodes():
    """Verify that Element.prototype.bcAppend safely appends nodes and coerces primitives without TypeError."""
    import os
    import shutil
    import subprocess

    app_js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    assert "Element.prototype.bcAppend" in app_js
    assert "a instanceof Node ? a : document.createTextNode(String(a))" in app_js

    node_bin = shutil.which("node")
    if not node_bin:
        return

    script = """
    class Node {
      constructor(type, text = '') {
        this.nodeType = type;
        this.textContent = text;
        this.childNodes = [];
      }
      appendChild(child) {
        if (!(child instanceof Node)) {
          throw new TypeError("Failed to execute 'appendChild' on 'Node': parameter 1 is not of type 'Node'.");
        }
        this.childNodes.push(child);
        return child;
      }
    }
    class Element extends Node {
      constructor(tag) { super(1); this.tagName = tag; }
    }
    class Text extends Node {
      constructor(text) { super(3, text); }
    }
    global.Node = Node;
    global.Element = Element;
    global.document = {
      createTextNode: (text) => new Text(text)
    };

    const fs = require('fs');
    const path = require('path');
    const code = fs.readFileSync(path.join(process.env.ROOT_DIR, 'web/app.js'), 'utf8');
    const helperCode = code.slice(0, code.indexOf('const $'));
    eval(helperCode);

    const el = new Element('div');
    const childEl = new Element('span');
    el.bcAppend('hello ', childEl, ' count: ', 42, ' active: ', true);

    if (el.childNodes.length !== 6) {
      console.error('Expected 6 children, got ' + el.childNodes.length);
      process.exit(1);
    }
    if (el.childNodes[0].textContent !== 'hello ') process.exit(2);
    if (el.childNodes[1] !== childEl) process.exit(3);
    if (el.childNodes[2].textContent !== ' count: ') process.exit(4);
    if (el.childNodes[3].textContent !== '42') process.exit(5);
    if (el.childNodes[4].textContent !== ' active: ') process.exit(6);
    if (el.childNodes[5].textContent !== 'true') process.exit(7);
    """
    env = {**os.environ, "ROOT_DIR": str(ROOT)}
    res = subprocess.run([node_bin, "-e", script], capture_output=True, text=True, env=env)
    assert res.returncode == 0, f"bcAppend verification failed: {res.stderr}"





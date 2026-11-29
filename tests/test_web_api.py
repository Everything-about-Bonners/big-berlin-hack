import re
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import IntegrationError
from app.main import app

ROOT = Path(__file__).parent.parent


def test_api_retry_logic():
    app_js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")

    # Check if network error and retry logic are present
    assert "let isNetworkError = false;" in app_js
    assert "const isRetryable = isNetworkError || (res && [502, 503, 504].includes(res.status));" in app_js
    assert 'const canRetryMethod = ["GET", "POST"].includes(method.toUpperCase());' in app_js
    assert "if (isRetryable && canRetryMethod) {" in app_js
    assert "await new Promise(r => setTimeout(r, 1500));" in app_js

    # Check that network error mapping to friendly updating message exists
    assert 'throw new Error("The app is updating, please try again in a few seconds");' in app_js

    # The server's own sentence ({"detail": ...}) instead of raw JSON; otherwise "Error <status>: <text>";
    # the status stays on the error object for the callers (path.js caseError)
    assert 'if (typeof j.detail === "string") detail = j.detail.trim();' in app_js
    assert "`Error ${res.status}: ${text.slice(0, 200).trim() || \"Request failed\"}${errorIdText}`" in app_js
    assert "e.status = res.status;" in app_js


def test_pdf_graceful_degradation(monkeypatch):
    client = TestClient(app)

    def mock_get_case(*args, **kwargs):
        raise IntegrationError("ClickHouse unreachable: RemoteProtocolError")

    monkeypatch.setattr("app.integrations.clickhouse.get_case", mock_get_case)

    response = client.get("/api/cases/123/pdf")

    assert response.status_code == 503
    assert response.headers["content-type"].startswith("text/html")
    assert "temporarily unavailable" in response.text.lower()


def test_insights_page_structure_and_csp():
    insights_html = (ROOT / "web" / "insights.html").read_text(encoding="utf-8")

    # Must load external script to comply with Caddy CSP: script-src 'self'
    assert '<script src="insights.js"></script>' in insights_html
    # Must not contain inline <script> tags
    inline_scripts = re.findall(r"<script(?![^>]*src=)[^>]*>", insights_html, flags=re.IGNORECASE)
    assert len(inline_scripts) == 0, f"Found inline scripts violating CSP: {inline_scripts}"

    # Required metrics elements
    assert 'id="median-time"' in insights_html
    assert 'id="service-city-tbody"' in insights_html
    assert 'id="missing-docs-tbody"' in insights_html

    # Statically served
    client = TestClient(app)
    res = client.get("/insights.html")
    assert res.status_code == 200
    assert "Public Insights" in res.text


def test_insights_js_dom_security():
    insights_js = (ROOT / "web" / "insights.js").read_text(encoding="utf-8")

    # Prevent DOM XSS: no innerHTML, outerHTML, or document.write
    assert "innerHTML" not in insights_js
    assert "outerHTML" not in insights_js
    assert "document.write" not in insights_js

    # Must use textContent for safe node population
    assert ".textContent =" in insights_js

    # Polling & API endpoint
    assert "fetch('/api/insights')" in insights_js or 'fetch("/api/insights")' in insights_js
    assert "setInterval(fetchInsights, 5000)" in insights_js


def test_get_insights_endpoint(monkeypatch):
    client = TestClient(app)
    monkeypatch.setattr(
        "app.integrations.clickhouse.get_insights",
        lambda: {
            "questions_per_service": {"anmeldung": 5},
            "questions_per_city": {"Berlin": 5},
            "median_answer_time_ms": 1420,
            "top_missing_documents": {"passport": 3},
        },
    )
    res = client.get("/api/insights")
    assert res.status_code == 200
    data = res.json()
    assert data["questions_per_service"] == {"anmeldung": 5}
    assert data["questions_per_city"] == {"Berlin": 5}
    assert data["median_answer_time_ms"] == 1420
    assert data["top_missing_documents"] == {"passport": 3}


def test_pdf_graceful_degrade():
    app_js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    assert "async function checkPdfRes(res)" in app_js
    assert "const data = await res.json();" in app_js
    assert "if (data && data.detail) msg = data.detail;" in app_js

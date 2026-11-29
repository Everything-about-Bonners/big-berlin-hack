from fastapi.testclient import TestClient

from app.config import IntegrationError
from app.main import app


def test_integration_error_graceful_degrade(monkeypatch):
    monkeypatch.setattr("app.auth.valid", lambda *args, **kwargs: True)

    def mock_get_case(*args, **kwargs):
        raise IntegrationError("ClickHouse unreachable: RemoteProtocolError")

    monkeypatch.setattr("app.integrations.clickhouse.get_case", mock_get_case)

    with TestClient(app) as client:
        response = client.get("/api/cases/test-case-id")
        assert response.status_code == 503
        assert response.json()["detail"] == "the case database is currently unreachable; please try again later"
        
        # Test /pdf endpoint fetch (download button or authenticated fetch) -> JSON
        response = client.get("/api/cases/test-case-id/pdf?type=official", headers={"sec-fetch-dest": "empty"})
        assert response.status_code == 503
        assert response.json()["detail"] == "the case database is currently unreachable; please try again later"
        
        # Test /pdf endpoint iframe -> HTML
        response = client.get("/api/cases/test-case-id/pdf", headers={"sec-fetch-dest": "iframe"})
        assert response.status_code == 503
        assert response.headers["content-type"].startswith("text/html")
        assert "Document temporarily unavailable" in response.text



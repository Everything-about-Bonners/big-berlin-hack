import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture(autouse=True)
def no_live_clickhouse(monkeypatch):
    """Tests never write to a real ClickHouse, even if the dev shell has the keys exported."""
    monkeypatch.delenv("CLICKHOUSE_HOST", raising=False)


@pytest.fixture(autouse=True)
def no_live_gemini(monkeypatch):
    """Tests use the deterministic Gemini stub, even if the dev shell has GEMINI_API_KEY exported."""
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)


@pytest.fixture(autouse=True)
def no_live_vonage(monkeypatch):
    """Tests never send a real SMS or Verify code, even if the dev shell has Vonage keys exported."""
    monkeypatch.delenv("VONAGE_API_KEY", raising=False)
    monkeypatch.delenv("VONAGE_API_SECRET", raising=False)

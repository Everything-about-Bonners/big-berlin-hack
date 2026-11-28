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

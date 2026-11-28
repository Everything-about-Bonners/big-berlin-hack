import pytest
from fastapi.testclient import TestClient

from app.agent import clear_cache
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


@pytest.fixture(autouse=True)
def isolated_store(monkeypatch, tmp_path):
    """Fresh shared store (rate limits, answer cache) per test; the shared answer cache is off by default
    so tests that age in-memory cache entries stay meaningful (tests that need it turn it on)."""
    monkeypatch.setenv("BUREAUCAT_STORE", str(tmp_path / "store.sqlite3"))
    monkeypatch.setenv("AGENT_SHARED_CACHE", "0")


@pytest.fixture(autouse=True)
def clear_agent_cache(isolated_store):
    """Ensure in-memory agent cache is cleared for each test."""
    clear_cache()


@pytest.fixture(autouse=True)
def clear_clickhouse_accounts():
    """Ensure in-memory ClickHouse accounts are cleared for each test."""
    from app.integrations import clickhouse
    with clickhouse._lock:
        clickhouse._accounts.clear()


@pytest.fixture(autouse=True)
def no_live_settings(monkeypatch, tmp_path):
    """Admin live settings (app/live_config.py): a missing file = all defaults, unless a test writes one."""
    from app import live_config

    monkeypatch.setenv("APP_SETTINGS_PATH", str(tmp_path / "settings.json"))
    live_config.reset_cache()
    yield
    live_config.reset_cache()

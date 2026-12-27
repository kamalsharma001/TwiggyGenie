import os

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.db.session import normalize_url
from app.main import app

client = TestClient(app)

def ready_with(url):
    app.dependency_overrides[get_settings] = lambda: Settings(_env_file=None, database_url=url)
    try:
        return client.get("/health/ready")
    finally:
        app.dependency_overrides.clear()

def test_live():
    assert client.get("/health/live").json() == {"status": "ok"}

def test_ready_without_database():
    r = ready_with(None)
    assert (r.status_code, r.json()["database"]) == (503, "not_configured")

def test_ready_unreachable_hides_secret():
    r = ready_with("postgresql://u:topsecret@127.0.0.1:1/x")
    assert (r.status_code, r.json()["database"]) == (503, "unavailable")
    assert "topsecret" not in r.text

@pytest.mark.skipif(not os.getenv("TEST_DATABASE_URL"), reason="needs PostgreSQL")
def test_ready_real_postgres():
    assert ready_with(os.environ["TEST_DATABASE_URL"]).status_code == 200

def test_config_defaults():
    s = Settings(_env_file=None)
    assert len(s.cities) == 6 and s.allergen_strict_mode
    assert normalize_url("postgres://a") == "postgresql+psycopg://a"

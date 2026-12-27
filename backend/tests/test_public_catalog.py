"""Targeted tests for read-only public catalogue endpoints."""
import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.main import app
from tests.test_commerce import engine, rid  # noqa: F401
from tests.test_database import pytestmark, url  # noqa: F401


@pytest.fixture
def client(url):  # noqa: F811
    settings = Settings(_env_file=None, database_url=url)
    app.dependency_overrides[get_settings] = lambda: settings
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_public_endpoints_require_city_without_error(client):
    r = client.get("/api/public/restaurants")
    assert r.status_code == 200
    assert r.json() == {"total": 0, "items": [], "city_required": True}

    d = client.get("/api/public/dishes")
    assert d.status_code == 200
    assert d.json() == {"total": 0, "items": [], "city_required": True}


def test_public_restaurants_and_menu_are_factual(client, engine):  # noqa: F811
    r = client.get("/api/public/restaurants", params={"city": "Delhi"})
    assert r.status_code == 200
    body = r.json()
    assert body["city_required"] is False
    assert body["total"] >= 1
    first = body["items"][0]
    assert first["eta_minutes"] is None
    assert "untrusted_description" in first

    menu = client.get(f"/api/public/restaurants/{first['id']}/menu")
    assert menu.status_code == 200
    dishes = menu.json()["dishes"]
    assert dishes
    # Without an authenticated user profile, public endpoints must never claim a dish is safe/eligible.
    assert all(d["eligible"] is False for d in dishes)

    found = client.get("/api/public/dishes", params={"city": "Delhi"})
    assert found.status_code == 200
    assert found.json()["city_required"] is False


def test_authenticated_catalogue_routes_stay_protected(client):
    assert client.get("/api/restaurants").status_code == 401
    assert client.get("/api/dishes").status_code == 401
    assert client.get(f"/api/restaurants/{rid('R1')}/menu").status_code == 401

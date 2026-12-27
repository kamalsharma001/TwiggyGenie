"""Tests for Genie Food Mood discovery layer."""
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.auth.security import issue_token
from app.core.config import Settings, get_settings
from app.db.seed import seed
from app.main import app
from app.models import User, UserProfile
from tests.test_database import pytestmark, url  # noqa: F401

SECRET = "test-food-mood-secret-0123456789abcdef"

CATALOG = {
    "restaurants": [
        {"id": "R921", "name": "Warm Hearth", "city": "Delhi", "cuisine": "North Indian", "rating": 4.7,
         "is_open": True, "price_band": 2, "latitude": 28.61, "longitude": 77.21},
        {"id": "R922", "name": "Sweet Studio", "city": "Delhi", "cuisine": "Desserts", "rating": 4.5,
         "is_open": True, "price_band": 2, "latitude": 28.61, "longitude": 77.21},
        {"id": "R923", "name": "Fresh Bowl", "city": "Delhi", "cuisine": "Healthy", "rating": 4.4,
         "is_open": True, "price_band": 2, "latitude": 28.61, "longitude": 77.21},
    ],
    "dishes": [
        {"id": "D9201", "restaurant_id": "R921", "name": "Dal Makhani", "diet": "veg", "jain_friendly": False,
         "allergens": ["dairy"], "spice_level": 2, "price_paise": 22000, "prep_minutes": 18, "available": True},
        {"id": "D9202", "restaurant_id": "R921", "name": "Chettinad Chicken", "diet": "nonveg", "jain_friendly": False,
         "allergens": [], "spice_level": 5, "price_paise": 34000, "prep_minutes": 25, "available": True},
        {"id": "D9203", "restaurant_id": "R921", "name": "Peanut Kadai Paneer", "diet": "veg", "jain_friendly": False,
         "allergens": ["peanuts", "dairy"], "spice_level": 4, "price_paise": 25000, "prep_minutes": 20, "available": True},
        {"id": "D9204", "restaurant_id": "R922", "name": "Gulab Jamun", "diet": "veg", "jain_friendly": True,
         "allergens": ["dairy"], "spice_level": 0, "price_paise": 12000, "prep_minutes": 10, "available": True},
        {"id": "D9205", "restaurant_id": "R923", "name": "Quinoa Salad", "diet": "veg", "jain_friendly": True,
         "allergens": [], "spice_level": 1, "price_paise": 24000, "prep_minutes": 12, "available": True},
    ],
}


@pytest.fixture
def env(url):  # noqa: F811
    settings = Settings(_env_file=None, database_url=url, jwt_secret=SECRET, llm_provider="demo")
    from app.db.session import get_engine
    engine = get_engine(url)
    with Session(engine) as s, s.begin():
        seed(s, CATALOG, "official")
    app.dependency_overrides[get_settings] = lambda: settings
    client = TestClient(app)

    def make_user(diet="veg", allergens=None, city="Delhi"):
        with Session(engine) as s, s.begin():
            user = User(email=f"fm-{uuid.uuid4().hex[:8]}@example.com", password_hash="unused")
            user.profile = UserProfile(
                name="Mood Tester", city=city, diet=diet, allergens=allergens or [],
                address_line="1 Test Road", default_budget_paise=100000,
            )
            s.add(user)
            s.flush()
            return {"Authorization": f"Bearer {issue_token(user.id, settings, 30)}"}

    yield client, make_user, settings
    app.dependency_overrides.clear()


def test_all_four_moods_and_public_city_requirement(env):
    client, _, _ = env
    moods = client.get("/api/moods").json()["moods"]
    assert [m["id"] for m in moods] == ["comfort", "spicy", "sweet", "light"]

    no_city = client.get("/api/public/moods/comfort/dishes")
    assert no_city.status_code == 200 and no_city.json()["city_required"] is True

    for mood_id in ("comfort", "spicy", "sweet", "light"):
        res = client.get(f"/api/public/moods/{mood_id}/dishes", params={"city": "Delhi"})
        assert res.status_code == 200, (mood_id, res.text)
        body = res.json()
        assert body["total"] >= 1
        assert all(i["eligible"] is False for i in body["items"])  # public never claims safe


def test_strict_diet_allergen_and_followup_filters(env):
    client, make_user, _ = env
    headers = make_user(diet="veg", allergens=["peanuts"])

    # Spicy mood must exclude Chettinad Chicken (nonveg) and Peanut Kadai Paneer (peanuts)
    spicy = client.post("/api/genie/mood", headers=headers, json={"mood": "spicy"}).json()
    assert spicy["total"] == 0
    assert spicy["empty_reason"]

    # Follow-up "less spicy" offers milder safe dishes
    milder = client.post("/api/genie/mood", headers=headers, json={
        "mood": "spicy", "message": "Show me something less spicy under ₹230",
    }).json()
    assert milder["total"] >= 1
    assert all(i["spice_level"] <= 2 and i["price_paise"] <= 23000 for i in milder["items"])
    assert all(i["diet"] == "veg" and "peanuts" not in (i["allergens"] or []) for i in milder["items"])

    # Light & Healthy explicitly states no nutritional values provided
    light = client.post("/api/genie/mood", headers=headers, json={"mood": "light"}).json()
    assert light["total"] >= 1
    assert "not listed in the dataset" in light["items"][0]["mood_reason"].lower()


def test_empty_result_for_unsupported_city_and_provider_fallback(env):
    client, make_user, settings = env
    broken = settings.model_copy(update={"llm_provider": "gemini", "llm_model": "gemini-2.5-flash", "gemini_api_key": None})
    app.dependency_overrides[get_settings] = lambda: broken
    headers = make_user(diet="veg", city="Mumbai")
    res = client.post("/api/genie/mood", headers=headers, json={"mood": "sweet"})
    assert res.status_code == 200
    assert res.json()["total"] == 0 and res.json()["empty_reason"]

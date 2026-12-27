"""Focused end-to-end tests for Genie real-catalogue MCP orchestration with the official dataset."""
import os
import secrets
import socket
import subprocess
import sys
import time

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.agent.service import handle_chat
from app.auth.security import issue_token
from app.core.config import ROOT, Settings
from app.db import official
from app.db.seed import seed
from app.models import Dish, Restaurant, User, UserProfile
from app.providers.provider import DemoProvider
from tests.test_database import pytestmark, url  # noqa: F401


@pytest.fixture(scope="module")
def official_env(url):  # noqa: F811
    engine = create_engine(url)
    catalog = official.convert(*official.read(ROOT / "data" / "official"))
    with Session(engine) as s, s.begin():
        assert not seed(s, catalog, "official")["failures"]
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    secret = secrets.token_urlsafe(32)
    env = os.environ | {
        "DATABASE_URL": url,
        "JWT_SECRET": secret,
        "DATA_MODE": "official",
        "EVAL_MODE": "true",
        "MCP_URL": f"http://127.0.0.1:{port}/mcp",
    }
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port), "--log-level", "warning"],
        env=env,
        cwd=ROOT / "backend",
    )
    base = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            if httpx.get(base + "/health/ready", timeout=2).status_code == 200:
                break
        except httpx.HTTPError:
            pass
        time.sleep(0.1)
    settings = Settings(
        _env_file=None,
        database_url=url,
        jwt_secret=secret,
        data_mode="official",
        mcp_url=f"{base}/mcp",
        mcp_timeout=15,
    )
    yield engine, settings
    proc.kill()
    proc.wait()
    engine.dispose()


def _make_user(engine, settings, city="Delhi", diet="veg", allergens=(), budget=1000):
    with Session(engine) as s, s.begin():
        user = User(is_eval=True)
        user.profile = UserProfile(
            city=city,
            diet=diet,
            allergens=list(allergens),
            address_line=f"1 Main Road, {city}",
            latitude=12.97 if city == "Bengaluru" else 28.61,
            longitude=77.59 if city == "Bengaluru" else 77.21,
            default_budget_paise=budget * 100,
        )
        s.add(user)
        s.flush()
        token = issue_token(user.id, settings, 30)
        return user.id, token


def _say(engine, settings, user_id, token, msg, cid=None, city=None):
    with Session(engine) as s:
        user = s.get(User, user_id)
        assert user is not None
        res = handle_chat(s, user, token, settings, DemoProvider(), msg, cid, city=city)
        s.commit()
        return res


def test_order_gulab_jamun_in_selected_city_end_to_end(official_env):
    engine, settings = official_env
    user_id, token = _make_user(engine, settings, city="Bengaluru", diet="veg", budget=2000)

    r1 = _say(engine, settings, user_id, token, "Order gulab jamun.", city="Bengaluru")
    cid = r1["conversation_id"]
    assert any(t["tool"] == "search_restaurants" and t["ok"] for t in r1["tool_trace"])
    assert r1["cards"].get("dishes"), "Expected interactive dish cards from search_restaurants"
    assert all("gulab jamun" in d["name"].lower() for d in r1["cards"]["dishes"])
    assert all(d.get("restaurant_name") for d in r1["cards"]["dishes"])

    # Verify strict Bengaluru city isolation against the database.
    with Session(engine) as s:
        for d in r1["cards"]["dishes"]:
            rest = s.query(Restaurant).filter(Restaurant.source_id == d["restaurant_id"]).one()
            assert rest.city == "Bengaluru", f"Expected Bengaluru, got {rest.city}"

    # "find the cheapest one" must report cheapest match without mutating cart yet.
    expected_cheapest = min(r1["cards"]["dishes"], key=lambda d: d["price_paise"])
    r2 = _say(engine, settings, user_id, token, "find the cheapest one", cid)
    assert expected_cheapest["name"] in r2["reply"]
    assert "cart" not in r2["cards"] or not r2["cards"]["cart"]["items"]

    # "add two gulab jamuns" must call add_to_cart directly with qty=2 and update cart immediately.
    r3 = _say(engine, settings, user_id, token, "add two gulab jamuns", cid)
    assert any(t["tool"] == "add_to_cart" and t["ok"] for t in r3["tool_trace"]), r3["tool_trace"]
    assert r3["cards"]["cart"]["items"][0]["quantity"] == 2
    assert r3["phase"] == "CART_READY"

    # Continue straight to checkout preview without repeating dish or city info (and NEVER place_order).
    r4 = _say(engine, settings, user_id, token, "preview order", cid)
    assert any(t["tool"] == "preview_order" and t["ok"] for t in r4["tool_trace"])
    assert not any(t["tool"] == "place_order" for t in r4["tool_trace"])
    assert r4["phase"] == "AWAITING_CONFIRMATION"
    assert r4["cards"]["preview"]["total_paise"] > 0


def test_cross_city_discovery_isolated_and_checkout_guarded(official_env):
    engine, settings = official_env
    # Profile city is Delhi, selected discovery city is Bengaluru -> search stays in Bengaluru, add blocked by city!
    user_id, token = _make_user(engine, settings, city="Delhi", diet="veg", budget=2000)

    r1 = _say(engine, settings, user_id, token, "Order gulab jamun.", city="Bengaluru")
    cid = r1["conversation_id"]
    assert r1["cards"].get("dishes")
    with Session(engine) as s:
        for d in r1["cards"]["dishes"]:
            rest = s.query(Restaurant).filter(Restaurant.source_id == d["restaurant_id"]).one()
            assert rest.city == "Bengaluru"

    # Backend enforces saved delivery city on cart mutation.
    r2 = _say(engine, settings, user_id, token, "add two gulab jamuns", cid)
    assert any(t["tool"] == "add_to_cart" and not t["ok"] for t in r2["tool_trace"])
    assert "cart" not in r2["cards"] or not r2["cards"]["cart"]["items"]


def test_unavailable_dish_returns_real_alternatives_in_selected_city(official_env):
    engine, settings = official_env
    user_id, token = _make_user(engine, settings, city="Bengaluru", diet="veg", budget=2000)

    res = _say(engine, settings, user_id, token, "Order unicorn pizza.", city="Bengaluru")
    search_steps = [t for t in res["tool_trace"] if t["tool"] == "search_restaurants"]
    assert len(search_steps) >= 2, "Expected initial dish search plus real alternatives lookup"
    assert res["cards"].get("restaurants"), "Expected real restaurant alternatives"
    assert "isn't available" in res["reply"].lower() or "couldn't find" in res["reply"].lower()
    # Ensure zero unicorn pizza was invented in cards.
    assert not res["cards"].get("dishes")
    with Session(engine) as s:
        for r in res["cards"]["restaurants"]:
            row = s.query(Restaurant).filter(Restaurant.source_id == r["id"]).one()
            assert row.city == "Bengaluru"
        assert s.query(Dish).filter(Dish.name.ilike("%unicorn%")).count() == 0

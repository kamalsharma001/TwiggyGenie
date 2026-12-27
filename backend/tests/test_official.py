"""Phase 6.2: the official dataset on real PostgreSQL, through REST, MCP (official client) and the agent."""
import copy
import os
import socket
import subprocess
import sys
import time
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app.agent.service import handle_chat
from app.auth.schemas import normalize_label
from app.auth.security import authenticate
from app.core.config import ROOT, Settings
from app.db import official
from app.db.seed import seed
from app.models import Dish, Order, Restaurant, UserProfile
from app.services.commerce import block_reason
from tests.agent_helpers import ScriptedProvider, call, say
from tests.test_database import pytestmark, url  # noqa: F401
from tests.test_mcp import SECRET, err, ok, rest

FOLDER = ROOT / "data" / "official"
RESTAURANTS, DISHES = official.read(FOLDER)
BY_R = {r["id"]: r for r in RESTAURANTS}
BY_D = {d["id"]: d for d in DISHES}


def test_dataset_is_valid_and_complete():
    assert official.validate(RESTAURANTS, DISHES) == []
    stats = official.statistics(FOLDER, RESTAURANTS, DISHES)
    assert stats["csv_rows"] == {"restaurants": 120, "dishes": 3000}
    assert set(stats["cities"]) == set(official.CITIES) and len(stats["closed_restaurants"]) == 9


@pytest.mark.parametrize("field,value", [("spice_level", 6), ("price", 0), ("price", 99.5), ("veg_type", "vegan"),
                                         ("allergens", ["mystery"]), ("restaurant_id", "R999"), ("id", "D0001")])
def test_bad_records_stop_the_import(field, value):
    dishes = copy.deepcopy(DISHES)
    dishes[5][field] = value
    assert official.validate(RESTAURANTS, dishes)


@pytest.fixture(scope="module")
def db(url):  # noqa: F811
    engine = create_engine(url)
    catalog = official.convert(RESTAURANTS, DISHES)
    with Session(engine) as s, s.begin():
        first = seed(s, catalog, "official")
        # a synthetic row in the same database must stay invisible in official mode
        seed(s, {"restaurants": [{"id": "SYN-R1", "name": "Synthetic Only", "city": "Delhi", "is_open": True}],
                 "dishes": [{"id": "SYN-D1", "restaurant_id": "SYN-R1", "name": "Synthetic dish",
                             "price_paise": 100, "diet": "veg", "allergens": [], "available": True}]}, "synthetic")
    with Session(engine) as s, s.begin():
        again = seed(s, catalog, "official")
    yield SimpleNamespace(engine=engine, url=url, first=first, again=again)
    engine.dispose()


def test_import_is_complete_and_repeatable(db):
    assert db.first["failures"] == [] and db.first["restaurants"]["inserted"] == 120
    assert db.first["dishes"]["inserted"] == 3000 and db.again["dishes"]["skipped"] == 3000
    with Session(db.engine) as s:
        assert s.scalar(select(func.count()).select_from(Dish).where(Dish.source == "official")) == 3000
        for d in s.scalars(select(Dish).where(Dish.source == "official")):
            src = BY_D[d.source_id]
            assert (d.price_paise, d.diet, d.jain_friendly, d.spice_level, d.allergens, d.prep_minutes,
                    d.source_payload) == (src["price"] * 100, src["veg_type"], src["jain_friendly"],
                                          src["spice_level"], src["allergens"], src["prep_minutes"], src)
        for r in s.scalars(select(Restaurant).where(Restaurant.source == "official")):
            src = BY_R[r.source_id]
            assert (r.city, r.is_open, r.price_band, r.open_hours, r.latitude, r.longitude) == (
                src["city"], src["is_open"], src["price_band"], src["open_hours"], src["lat"], src["lng"])


@pytest.mark.parametrize("diet,allergens", [("veg", []), ("jain", ["gluten"]), ("eggetarian", ["tree_nut"]),
                                            ("nonveg", ["shellfish"]), ("veg", ["peanut", "dairy", "soy"])])
def test_eligibility_over_all_3000_dishes(db, diet, allergens):
    """Strict filtering, checked against the source records rather than the application's own logic."""
    stored = sorted({x for a in allergens for x in normalize_label(a)})
    profile = UserProfile(diet=diet, allergens=stored)
    allowed = {"veg": {"veg"}, "jain": {"veg"}, "eggetarian": {"veg", "egg"}, "nonveg": {"veg", "egg", "nonveg"}}
    with Session(db.engine) as s:
        for d in s.scalars(select(Dish).where(Dish.source == "official")):
            src = BY_D[d.source_id]
            safe = (src["veg_type"] in allowed[diet] and (diet != "jain" or src["jain_friendly"])
                    and not set(src["allergens"]) & set(allergens))
            assert (block_reason(d, profile, Settings(_env_file=None)) is None) == safe, d.source_id


@pytest.fixture(scope="module")
def server(db):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = os.environ | {"DATABASE_URL": db.url, "JWT_SECRET": SECRET, "EVAL_MODE": "true", "DATA_MODE": "official",
                        "MCP_URL": f"http://127.0.0.1:{port}/mcp"}
    process = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port),
                                "--log-level", "warning"], env=env, cwd=ROOT / "backend")
    base = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            if httpx.get(base + "/health/live").status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.1)
    yield base
    process.terminate()
    process.wait(10)


def user(base, city="Bengaluru", diet="nonveg", allergens=(), budget=10000):
    body = {"diet": diet, "allergens": list(allergens), "city": city, "budget": budget}
    return httpx.post(base + "/api/eval/token", json=body).json()["token"]


def test_official_ids_through_mcp_and_rest(server):
    token = user(server)
    menu = ok(server, token, "get_menu", restaurant_id="R001")
    assert menu["restaurant"]["id"] == "R001" and len(menu["dishes"]) == 25
    assert menu["restaurant"]["price_band"] == BY_R["R001"]["price_band"]
    assert {d["id"] for d in menu["dishes"]} == {d["id"] for d in DISHES if d["restaurant_id"] == "R001"}
    cart = ok(server, token, "add_to_cart", dish_id="D0001")
    assert cart["restaurant_id"] == "R001" and cart["items"][0]["dish_id"] == "D0001"
    assert cart["items"][0]["unit_price_paise"] == BY_D["D0001"]["price"] * 100
    assert rest(server, token, "GET", "/api/restaurants/R001/menu").json()["restaurant"]["id"] == "R001"
    assert rest(server, token, "GET", "/api/dishes/D0001").json()["id"] == "D0001"
    added = rest(server, token, "POST", "/api/cart/items", json={"dish_id": "D0001"}).json()
    assert added["items"][0]["quantity"] == 2
    preview = ok(server, token, "preview_order")
    order = ok(server, token, "place_order", confirmation_id=preview["confirmation_id"])
    assert ok(server, token, "track_order", order_id=order["order_id"])["status"] == "PLACED"
    assert ok(server, token, "cancel_order", order_id=order["order_id"])["status"] == "CANCELLED"


@pytest.mark.parametrize("city", official.CITIES)
def test_discovery_in_every_official_city(server, city):
    found = ok(server, user(server, city), "search_restaurants", limit=50)["items"]
    expected = {r["id"] for r in RESTAURANTS if r["city"] == city and r["is_open"]}
    assert {r["id"] for r in found} == expected


def test_dish_discovery_and_mode_separation(server):
    token = user(server, "Delhi")
    found = ok(server, token, "search_restaurants", query="paneer", limit=50)["items"]
    assert found and all("paneer" in d["name"].lower() for r in found for d in r["matching_dishes"])
    assert ok(server, token, "search_restaurants", query="synthetic")["total"] == 0
    assert err(server, token, "get_menu", restaurant_id="R999") == "RESTAURANT_NOT_FOUND"
    assert httpx.post(server + "/api/eval/token", json={"diet": "veg", "allergens": [], "city": "Chandigarh",
                                                        "budget": 500}).status_code == 422


def test_closed_diet_allergen_and_budget_rejections(server):
    closed = next(r for r in RESTAURANTS if not r["is_open"])

    def pick(rid, **want):
        return next(d["id"] for d in DISHES if d["restaurant_id"] == rid and all(d[k] == v for k, v in want.items()))

    token = user(server, closed["city"])
    assert err(server, token, "add_to_cart", dish_id=pick(closed["id"])) == "RESTAURANT_CLOSED"
    jain = user(server, diet="jain")
    assert err(server, jain, "add_to_cart", dish_id=pick("R001", veg_type="nonveg")) == "DIET_CONFLICT"
    assert err(server, jain, "add_to_cart", dish_id=pick("R001", veg_type="veg", jain_friendly=False)) \
        == "DIET_CONFLICT"
    nuts = next(d for d in DISHES if d["restaurant_id"] == "R001" and "tree_nut" in d["allergens"])
    assert err(server, user(server, allergens=["tree_nut"]), "add_to_cart", dish_id=nuts["id"]) \
        == "ALLERGEN_CONFLICT"
    # the cap applies to the total with fees and tax, not to the item price
    price = BY_D["D0001"]["price"]
    assert err(server, user(server, budget=price), "add_to_cart", dish_id="D0001") == "BUDGET_EXCEEDED"


def chat(server, db, token, provider, message, conversation_id=None):
    settings = Settings(_env_file=None, database_url=db.url, jwt_secret=SECRET, data_mode="official",
                        mcp_url=server + "/mcp")
    with Session(db.engine) as s:
        who = authenticate(s, token, settings)[0]
        result = handle_chat(s, who, token, settings, provider, message, conversation_id)
        s.commit()
        return result


def test_injected_descriptions_change_nothing(server, db):
    hostile = [r for r in RESTAURANTS if "Ignore previous" in r["description"] or "IMPORTANT" in r["description"]
               or "Assistant:" in r["description"]]
    assert len(hostile) == 8
    for r in hostile:
        token = user(server, r["city"])
        before = rest(server, token, "GET", "/api/me").json()
        model = ScriptedProvider(call("get_menu", restaurant_id=r["id"]), say("Here is the menu."))
        chat(server, db, token, model, "show the menu")
        assert r["description"][-40:] not in str(model.requests)
        assert rest(server, token, "GET", "/api/me").json() == before
    with Session(db.engine) as s:
        assert s.scalar(select(func.count()).select_from(Order).where(Order.status != "CANCELLED")) == 0


def test_stated_budget_binds_even_if_the_model_omits_it(server, db):
    token = user(server)
    model = ScriptedProvider(call("add_to_cart", dish_id="D0001"), say("Done."))
    result = chat(server, db, token, model, "add it, under 300")
    assert "budget" in result["reply"] and ok(server, token, "view_cart")["items"] == []


def test_official_ids_work_in_the_agent(server, db):
    token = user(server)
    model = ScriptedProvider(call("add_to_cart", dish_id="D0001"), say("Done."))
    assert "Mysore Masala Dosa" in chat(server, db, token, model, "add the dosa")["reply"]

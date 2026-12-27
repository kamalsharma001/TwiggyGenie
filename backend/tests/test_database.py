import os
import subprocess
import sys
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, func, inspect, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.core.config import ROOT
from app.db import official
from app.db.seed import seed, uid
from app.db.session import normalize_url
from app.models import (
    Base,
    Cart,
    CartItem,
    Dish,
    Order,
    OrderItem,
    OrderPreview,
    OrderStatusEvent,
    Restaurant,
    User,
    UserProfile,
)

ADMIN = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not ADMIN, reason="needs PostgreSQL")
CATALOG = official.convert(*official.read(ROOT / "data" / "official"))

def alembic(url, *args):
    subprocess.run([sys.executable, "-m", "alembic", *args], check=True, capture_output=True,
                   cwd=ROOT / "backend", env=os.environ | {"DATABASE_URL": url})

@pytest.fixture(scope="module")
def url():
    name = f"test_{uuid.uuid4().hex}"
    admin = create_engine(normalize_url(ADMIN), isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text(f"CREATE DATABASE {name}"))
    target = admin.url.set(database=name).render_as_string(hide_password=False)
    alembic(target, "upgrade", "head")
    yield target
    with admin.connect() as c:
        c.execute(text(f"DROP DATABASE {name} WITH (FORCE)"))

@pytest.fixture(scope="module")
def engine(url):
    e = create_engine(url)
    with Session(e) as s, s.begin():
        first = seed(s, CATALOG, "official")
    assert first["restaurants"]["inserted"] == 120 and first["dishes"]["inserted"] == 3000
    yield e
    e.dispose()

@pytest.fixture
def db(engine):
    with engine.connect() as c:
        outer = c.begin()
        with Session(c, join_transaction_mode="create_savepoint") as s:
            yield s
        outer.rollback()

def rejected(db, row):
    with pytest.raises(IntegrityError), db.begin_nested():
        db.add(row)

def count(db, model):
    return db.scalar(select(func.count()).select_from(model))

def test_reseed_is_idempotent_and_repairs(db):
    again = seed(db, CATALOG, "official")
    assert again["dishes"] == {"inserted": 0, "updated": 0, "skipped": 3000, "failed": 0}
    assert again["restaurants"]["skipped"] == 120
    changed = CATALOG["dishes"][0] | {"price_paise": 1}
    assert seed(db, {"restaurants": [], "dishes": [changed]}, "official")["dishes"]["updated"] == 1
    assert (count(db, Restaurant), count(db, Dish)) == (120, 3000)

def test_bad_records_reported_not_stored(db):
    base = CATALOG["dishes"][0]
    bad = [base | {"id": "a", "price_paise": 10.5}, base | {"id": "b", "restaurant_id": "none"},
           base | {"id": "c", "diet": "vegan"}, base | {"id": "d", "allergens": "dairy"}]
    report = seed(db, {"restaurants": [], "dishes": bad}, "official")
    assert report["dishes"]["failed"] == 4 and len(report["failures"]) == 4
    assert count(db, Dish) == 3000

def test_relationships_source_ids_nulls_and_paise(db):
    r = db.get(Restaurant, uid("official", "restaurant", "R001"))
    assert len(r.dishes) == 25 and r.dishes[0].restaurant is r
    assert db.scalar(select(func.sum(Dish.price_paise))) == sum(d["price_paise"] for d in CATALOG["dishes"])
    # Isolated check that NULL allergens are preserved when explicitly seeded by a test fixture.
    null_rest = {"id": "NULL-R1", "name": "Fixture Place", "city": "Delhi", "is_open": True}
    null_dish = CATALOG["dishes"][0] | {"id": "NULL-TEST-1", "restaurant_id": "NULL-R1", "allergens": None}
    assert seed(db, {"restaurants": [null_rest], "dishes": [null_dish]}, "fixture")["dishes"]["inserted"] == 1
    assert db.get(Dish, uid("fixture", "dish", "NULL-TEST-1")).allergens is None

def make_user(db):
    user = User(profile=UserProfile(diet="veg", city="Delhi"))
    db.add(user)
    db.flush()
    return user

def make_cart(db):
    user = make_user(db)
    dish = db.get(Dish, uid("official", "dish", "D0001"))
    cart = Cart(user_id=user.id, restaurant_id=dish.restaurant_id)
    db.add(cart)
    db.flush()
    return user, cart, dish

def item(cart, dish, **kw):
    fields = {"cart_id": cart.id, "restaurant_id": dish.restaurant_id, "dish_id": dish.id,
              "quantity": 1, "unit_price_paise": dish.price_paise}
    return CartItem(**(fields | kw))

def test_cart_constraints(db):
    user, cart, dish = make_cart(db)
    db.add(item(cart, dish))
    db.flush()
    assert user.carts == [cart] and len(cart.items) == 1
    rejected(db, item(cart, dish))
    rejected(db, item(cart, db.get(Dish, uid("official", "dish", "D0026"))))
    rejected(db, Cart(user_id=user.id))
    rejected(db, Cart(user_id=uuid.uuid4()))
    rejected(db, User(profile=UserProfile(diet="vegan", city="Delhi")))

def test_order_ownership_single_use_and_history(db):
    user, cart, dish = make_cart(db)
    other = make_user(db)

    def preview(owner, **kw):
        t = datetime.now(UTC)
        return OrderPreview(user_id=owner.id, cart_id=cart.id, cart_version=1, cart_fingerprint="f",
                            token_hash=uuid.uuid4().hex, total_paise=100, snapshot={}, created_at=t,
                            **({"expires_at": t + timedelta(minutes=5)} | kw))

    rejected(db, preview(other))
    rejected(db, preview(user, expires_at=datetime.now(UTC) - timedelta(days=1)))
    p = preview(user)
    db.add(p)
    db.flush()

    def order(owner=user, total=100):
        return Order(user_id=owner.id, restaurant_id=dish.restaurant_id, preview_id=p.id,
                     subtotal_paise=100, total_paise=total, address_snapshot={})

    rejected(db, order(other))
    rejected(db, order(total=99))
    o = order()
    db.add(o)
    db.flush()
    rejected(db, order())
    rejected(db, OrderItem(order_id=o.id, dish_name="x", quantity=2, unit_price_paise=5, line_total_paise=9))
    db.add(OrderStatusEvent(order_id=o.id, to_status="PLACED", source="system"))
    db.flush()
    for sql in ("UPDATE order_status_events SET source='user'", "DELETE FROM order_status_events",
                "DELETE FROM orders"):
        with pytest.raises(DBAPIError), db.begin_nested():
            db.execute(text(sql))

def test_migration_round_trip_and_no_drift(url):
    name = f"mig_{uuid.uuid4().hex}"
    admin = create_engine(url, isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text(f"CREATE DATABASE {name}"))
    target = admin.url.set(database=name).render_as_string(hide_password=False)
    e = create_engine(target)
    try:
        for step in (("upgrade", "head"), ("check",), ("downgrade", "base")):
            alembic(target, *step)
        assert inspect(e).get_table_names() == ["alembic_version"]
        alembic(target, "upgrade", "head")
        alembic(target, "upgrade", "head")
        assert set(Base.metadata.tables) <= set(inspect(e).get_table_names())
        indexes = {i["name"] for i in inspect(e).get_indexes("dishes")}
        assert {"ix_dishes_diet_price_paise", "ix_dishes_rating"} <= indexes
    finally:
        e.dispose()
        with admin.connect() as c:
            c.execute(text(f"DROP DATABASE {name} WITH (FORCE)"))
        admin.dispose()


def test_batched_seed_mixed_counts_duplicates_and_rollback(db):
    base_rest = {"id": "BULK-R1", "name": "Bulk Place", "city": "Delhi", "is_open": True}
    d_new = CATALOG["dishes"][0] | {"id": "BULK-D1", "restaurant_id": "BULK-R1", "price_paise": 15000}
    d_dup = CATALOG["dishes"][0] | {"id": "BULK-D1", "restaurant_id": "BULK-R1", "price_paise": 16000}
    d_upd = CATALOG["dishes"][0] | {"price_paise": 99999}
    d_same = CATALOG["dishes"][1]
    d_bad_fk = CATALOG["dishes"][0] | {"id": "BULK-BAD-FK", "restaurant_id": "MISSING-REST"}
    d_bad_diet = CATALOG["dishes"][0] | {"id": "BULK-BAD-DIET", "restaurant_id": "BULK-R1", "diet": "invalid"}

    rep = seed(
        db,
        {"restaurants": [base_rest], "dishes": [d_new, d_dup, d_upd, d_same, d_bad_fk, d_bad_diet]},
        source="official",
        batch_size=250,
    )
    assert rep["restaurants"] == {"inserted": 1, "updated": 0, "skipped": 0, "failed": 0}
    assert rep["dishes"] == {"inserted": 1, "updated": 1, "skipped": 1, "failed": 3}
    assert {f["reason"] for f in rep["failures"]} == {"duplicate id in input", "IntegrityError"}
    assert db.get(Dish, uid("official", "dish", "BULK-D1")).price_paise == 15000
    assert db.get(Dish, uid("official", "dish", CATALOG["dishes"][0]["id"])).price_paise == 99999

    # Running the same valid subset again skips everything (zero unnecessary updates).
    again = seed(db, {"restaurants": [base_rest], "dishes": [d_new, d_upd, d_same]}, source="official", batch_size=250)
    assert again["restaurants"] == {"inserted": 0, "updated": 0, "skipped": 1, "failed": 0}
    assert again["dishes"] == {"inserted": 0, "updated": 0, "skipped": 3, "failed": 0}
    assert count(db, Restaurant) == 121 and count(db, Dish) == 3001

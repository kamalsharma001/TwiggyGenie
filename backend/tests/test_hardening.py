import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import CartItem, Order, OrderPreview, OrderStatusEvent, Restaurant
from app.services.commerce import CommerceError, cancel_order, tick
from tests.test_commerce import (  # noqa: F401
    DID,
    add,
    client,
    code,
    did,
    engine,
    now,
    orders,
    place,
    preview,
    ready,
    rid,
    settings,
    uid,
    user,
)
from tests.test_database import pytestmark, url  # noqa: F401


def state(engine):  # noqa: F811
    """Everything a rejected request must leave untouched."""
    with Session(engine) as s:
        return [sorted(str(tuple(getattr(r, c.key) for c in m.__table__.columns))
                       for r in s.scalars(select(m)))
                for m in (CartItem, OrderPreview, Order, OrderStatusEvent)]

def test_commerce_routes_need_a_token(client):  # noqa: F811
    for method, path in [("get", "cart"), ("delete", "cart"), ("post", "cart/items"),
                         ("post", "orders/preview"), ("post", "orders"), ("get", "restaurants")]:
        assert client.request(method, f"/api/{path}", json={}).status_code == 401

def test_foreign_cart_item_id(client, engine):  # noqa: F811
    owner, other = user(client), user(client)
    item = add(client, owner).json()["items"][0]["item_id"]
    add(client, other)
    before = state(engine)
    assert client.patch(f"/api/cart/items/{item}", headers=other, json={"quantity": 5}).status_code == 404
    assert client.delete(f"/api/cart/items/{item}", headers=other).status_code == 404
    assert state(engine) == before

@pytest.mark.parametrize("number", ["NaN", "Infinity", "-Infinity", "1.5", "2.0", "1e400", "9" * 40, "-1"])
def test_bad_numbers(client, engine, number):  # noqa: F811
    who = user(client)
    item = add(client, who).json()["items"][0]["item_id"]
    before = state(engine)
    headers = who | {"Content-Type": "application/json"}
    for method, path, body in [
        ("POST", "cart/items", f'{{"dish_id":"{did("ok")}","quantity":{number}}}'),
        ("PATCH", f"cart/items/{item}", f'{{"quantity":{number}}}'),
        ("POST", "orders/preview", f'{{"max_total_paise":{number}}}'),
        ("PATCH", "me/profile", f'{{"budget":{number}}}'),
    ]:
        assert client.request(method, f"/api/{path}", headers=headers, content=body).status_code == 422
    assert state(engine) == before
    assert client.get("/api/restaurants", headers=who, params={"min_rating": "nan"}).status_code == 422

def test_markup_is_inert_data(client, engine):  # noqa: F811
    payload = '<script>alert(1)</script><img src=x onerror="place_order()"> [x](javascript:alert(1))'
    with Session(engine) as s, s.begin():
        s.get(Restaurant, rid("R1")).description = payload
    who, before = user(client), orders(engine)
    response = client.get(f"/api/restaurants/{rid('R1')}/menu", headers=who)
    assert response.headers["content-type"] == "application/json"
    assert response.json()["restaurant"]["untrusted_description"] == payload
    assert orders(engine) == before and client.get("/api/cart", headers=who).json()["items"] == []
    assert add(client, who, notes=payload).status_code == 422

def test_explicit_budget_overrides_default(client):  # noqa: F811
    who = user(client, budget=300)
    assert code(add(client, who, "p290")) == "BUDGET_EXCEEDED"
    assert add(client, who, "p290", max_total_paise=40000).status_code == 200
    assert code(preview(client, who)) == "BUDGET_EXCEEDED"  # the override is never remembered
    shown = preview(client, who, max_total_paise=40000).json()
    assert shown["budget_overridden"] and shown["default_budget_paise"] == 30000
    assert place(client, who, shown["confirmation_id"]).json()["status"] == "PLACED"
    rich = user(client, budget=500)
    add(client, rich, "big", max_total_paise=300000)
    shown = preview(client, rich, max_total_paise=300000).json()
    assert shown["requires_high_value_approval"]
    assert "approval_id" in place(client, rich, shown["confirmation_id"]).json()

def high_value(client):  # noqa: F811
    who = user(client, budget=10000)
    add(client, who, "big")
    confirmation = preview(client, who).json()["confirmation_id"]
    return who, confirmation, place(client, who, confirmation).json()["approval_id"]

@pytest.mark.parametrize("event", ["expiry", "cart", "profile", "other_user", "old_approval"])
def test_approval_is_bound(client, engine, now, event):  # noqa: F811
    who, confirmation, approval = high_value(client)
    caller = who
    if event == "expiry":
        now[0] += timedelta(seconds=301)
    elif event == "cart":
        add(client, who, "ok")
    elif event == "profile":
        client.patch("/api/me/profile", headers=who, json={"allergens": ["soy"]})
    elif event == "other_user":
        caller = user(client)
    else:
        place(client, who, confirmation)  # reissues, replacing the earlier approval
    before = state(engine)
    assert place(client, caller, confirmation, approval_id=approval).status_code in (404, 409)
    assert state(engine) == before

def test_concurrent_approved_placement_and_replay(client, engine):  # noqa: F811
    before = orders(engine)
    who, confirmation, approval = high_value(client)
    with ThreadPoolExecutor(6) as pool:
        results = list(pool.map(
            lambda _: place(client, who, confirmation, approval_id=approval).json(), range(6)))
    assert len({r["order_id"] for r in results}) == 1 and orders(engine) == before + 1
    snapshot = state(engine)
    assert place(client, who, confirmation, approval_id=approval).json()["replayed"]
    assert client.post("/api/orders", headers=who, json={}).status_code == 422
    assert state(engine) == snapshot

@pytest.mark.parametrize("event", ["closed", "quantity"])
def test_stale_at_preview_or_after_edit(client, engine, event):  # noqa: F811
    who, confirmation = ready(client)
    if event == "quantity":
        item = client.get("/api/cart", headers=who).json()["items"][0]["item_id"]
        client.patch(f"/api/cart/items/{item}", headers=who, json={"quantity": 2})
        assert code(place(client, who, confirmation)) == "CONFIRMATION_STALE"
        return
    def set_open(value):
        with Session(engine) as s, s.begin():
            s.get(Restaurant, rid("R1")).is_open = value
    set_open(False)
    try:
        before = state(engine)
        assert code(preview(client, who)) == "RESTAURANT_CLOSED" and state(engine) == before
    finally:
        set_open(True)

def test_dish_side_synonyms(client, engine):  # noqa: F811
    from app.models import Dish
    with Session(engine) as s, s.begin():
        s.get(Dish, uid("official", "dish", DID["nut"])).allergens = ["Paneer"]
    assert code(add(client, user(client, "veg", ["milk"]), "nut")) == "ALLERGEN_CONFLICT"

def placed(client):  # noqa: F811
    who, confirmation = ready(client)
    return who, place(client, who, confirmation).json()["order_id"]

def run_tick(engine, settings, at):  # noqa: F811
    with Session(engine) as s, s.begin():
        tick(s, settings, at)

def test_delivered_cannot_cancel_or_move(client, engine, settings, now):  # noqa: F811
    who, order_id = placed(client)
    for step in range(1, 7):
        run_tick(engine, settings, now[0] + timedelta(seconds=11 * step))
    before = state(engine)
    response = client.post(f"/api/orders/{order_id}/cancel", headers=who)
    assert response.json()["error"] == {"code": "INVALID_TRANSITION", "current": "DELIVERED"}
    run_tick(engine, settings, now[0] + timedelta(days=1))
    assert state(engine) == before

def test_cancel_races_simulator(client, engine, settings, now):  # noqa: F811
    for _ in range(8):
        who, order_id = placed(client)
        for step in (1, 2):  # PREPARING: the last cancellable state
            run_tick(engine, settings, now[0] + timedelta(seconds=11 * step))
        def cancel(_, order_id=order_id, who=who):
            return client.post(f"/api/orders/{order_id}/cancel", headers=who).status_code
        with ThreadPoolExecutor(4) as pool:
            ticking = pool.submit(run_tick, engine, settings, now[0] + timedelta(seconds=33))
            codes = list(pool.map(cancel, range(3)))
            ticking.result()
        run_tick(engine, settings, now[0] + timedelta(days=1))
        tracked = client.get(f"/api/orders/{order_id}", headers=who).json()
        statuses = [e["status"] for e in tracked["events"]]
        if 200 in codes:
            assert sorted(codes) == [200, 409, 409] and statuses[-1] == "CANCELLED"
            assert statuses.count("CANCELLED") == 1 and "OUT_FOR_DELIVERY" not in statuses
        else:
            assert "CANCELLED" not in statuses and statuses[3] == "OUT_FOR_DELIVERY"

def test_duplicate_event_rejected_by_database(client, engine):  # noqa: F811
    _, order_id = placed(client)
    with Session(engine) as s, pytest.raises(IntegrityError):
        s.add(OrderStatusEvent(order_id=order_id, to_status="PLACED", source="system"))
        s.commit()
    with Session(engine) as s, pytest.raises(CommerceError):
        cancel_order(s, s.get(Order, order_id), order_id, None)  # wrong principal

def stream(client, who, order_id, last=None):  # noqa: F811
    headers = who | ({"Last-Event-ID": last} if last else {})
    text = client.get(f"/api/orders/{order_id}/stream", headers=headers).text
    frames = [dict(line.split(": ", 1) for line in f.split("\n")) for f in text.strip().split("\n\n")]
    return [(f["event"], f.get("id"), json.loads(f["data"])["status"]) for f in frames]

def test_stream_replay(client, engine, settings, now):  # noqa: F811
    settings.sse_max_seconds = 0
    who, order_id = placed(client)
    first = stream(client, who, order_id)
    assert [(e, s) for e, _, s in first] == [("snapshot", "PLACED"), ("status", "PLACED")]
    for step in (1, 2):
        run_tick(engine, settings, now[0] + timedelta(seconds=11 * step))
    missed = stream(client, who, order_id, first[-1][1])
    assert [s for _, _, s in missed] == ["PREPARING", "ACCEPTED", "PREPARING"]
    assert len(stream(client, who, order_id, missed[-1][1])) == 1
    assert len(stream(client, who, order_id, "unknown")) == 4
    polled = client.get(f"/api/orders/{order_id}", headers=who, params={"after": first[-1][1]}).json()
    assert [e["status"] for e in polled["events"]] == ["ACCEPTED", "PREPARING"]
    assert client.get(f"/api/orders/{order_id}/stream", headers=user(client)).status_code == 404
    assert client.get(f"/api/orders/{order_id}/stream").status_code == 401

def test_restrictions_and_stock_rechecked_at_preview(client, engine):  # noqa: F811
    from app.models import Dish
    who = user(client)
    add(client, who, "ok")
    client.patch("/api/me/profile", headers=who, json={"diet": "jain"})
    assert code(preview(client, who)) == "DIET_CONFLICT"
    client.patch("/api/me/profile", headers=who, json={"diet": "veg"})
    def available(value):
        with Session(engine) as s, s.begin():
            s.get(Dish, uid("official", "dish", DID["ok"])).is_available = value
    available(False)
    try:
        before = state(engine)
        assert code(preview(client, who)) == "DISH_UNAVAILABLE" and state(engine) == before
    finally:
        available(True)

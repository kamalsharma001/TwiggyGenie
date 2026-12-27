"""All commerce rules. REST (and later MCP) must call these; callers pass an authenticated user.
Every mutation locks the user's row first, serialising that user's cart, preview and placement."""
import hashlib
import json
import math
import secrets
import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.auth.schemas import normalize_label
from app.core.config import Settings
from app.models import (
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
from app.services.ids import is_live, public_id

MAX_QUANTITY = 20
HIGH_VALUE_PAISE = 200_000
FLOW = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
CANCELLABLE = FLOW[:3]

class CommerceError(Exception):
    def __init__(self, code: str, status: int = 409, **extra: Any):
        super().__init__(code)
        self.code, self.status, self.extra = code, status, extra

def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()

def lock_user(session: Session, user: User) -> UserProfile:
    session.execute(select(User.id).where(User.id == user.id).with_for_update())
    return profile_of(session, user)

def profile_of(session: Session, user: User) -> UserProfile:
    profile = session.get(UserProfile, user.id, populate_existing=True)
    if profile is None:
        raise CommerceError("PROFILE_REQUIRED")
    return profile

def block_reason(dish: Dish, profile: UserProfile, settings: Settings) -> str | None:
    allowed = {"veg": {"veg"}, "jain": {"veg"}, "eggetarian": {"veg", "egg"},
               "nonveg": {"veg", "egg", "nonveg"}}[profile.diet]
    if dish.diet not in allowed or (profile.diet == "jain" and dish.jain_friendly is not True):
        return "DIET_CONFLICT"
    if not profile.allergens:
        return None
    declared, declared_unknown = canonical(profile.allergens)
    if dish.allergens is not None:
        found, dish_unknown = canonical(dish.allergens)
        if found & declared or dish_unknown & declared_unknown:
            return "ALLERGEN_CONFLICT"
    if settings.allergen_strict_mode:  # anything that cannot be verified is blocked
        if declared_unknown:
            return "ALLERGEN_UNVERIFIABLE"
        if dish.allergens is None:
            return "ALLERGEN_INFORMATION_INCOMPLETE"
        if dish_unknown:
            return "ALLERGEN_LABEL_UNRECOGNIZED"
    return None

def canonical(labels: list[str]) -> tuple[set[str], set[str]]:
    """(recognised canonical allergens, normalised unrecognised labels)."""
    known: set[str] = set()
    unknown: set[str] = set()
    for label in labels:
        mapped = normalize_label(label)
        if mapped is None:
            unknown.add(" ".join(str(label).split()).casefold())
        else:
            known.update(mapped)
    return known, unknown

def travel_minutes(restaurant: Restaurant, profile: UserProfile, settings: Settings) -> int | None:
    """Straight-line estimate. None when either location is unknown."""
    a, b, c, d = restaurant.latitude, restaurant.longitude, profile.latitude, profile.longitude
    if a is None or b is None or c is None or d is None:
        return None
    lat1, lat2 = math.radians(a), math.radians(c)
    h = (math.sin((lat2 - lat1) / 2) ** 2
         + math.cos(lat1) * math.cos(lat2) * math.sin(math.radians(d - b) / 2) ** 2)
    km = 12742 * math.asin(math.sqrt(h))
    return math.ceil(km / settings.travel_speed_kmh * 60)

def eta(prep: list[int | None], travel: int | None) -> int | None:
    known = [p for p in prep if p is not None]
    return None if travel is None or not known or len(known) != len(prep) else max(known) + travel

def price(lines: list[tuple[int, int]], settings: Settings) -> dict[str, int]:
    """The only pricing function. Tax is on food subtotal, rounded half up."""
    subtotal = sum(p * q for p, q in lines)
    fees = (settings.delivery_fee_paise, settings.packaging_fee_paise) if lines else (0, 0)
    tax = (subtotal * settings.tax_percent + 50) // 100
    return {"subtotal_paise": subtotal, "delivery_fee_paise": fees[0], "packaging_fee_paise": fees[1],
            "tax_paise": tax, "total_paise": subtotal + tax + sum(fees)}

def budget_cap(profile: UserProfile, requested: int | None) -> int | None:
    """An explicit request replaces the saved default, up or down. Callers must never invent one."""
    return requested if requested is not None else profile.default_budget_paise

def check_budget(total: int, cap: int | None) -> None:
    if cap is not None and total > cap:
        raise CommerceError("BUDGET_EXCEEDED", total_paise=total, budget_paise=cap)

def active_cart(session: Session, user: User) -> Cart | None:
    return session.scalar(select(Cart).where(Cart.user_id == user.id, Cart.status == "ACTIVE")
                          .execution_options(populate_existing=True))

def lines_of(session: Session, cart: Cart | None, lock: bool = False) -> list[tuple[CartItem, Dish]]:
    if cart is None:
        return []
    query = (select(CartItem, Dish).join(Dish, Dish.id == CartItem.dish_id)
             .where(CartItem.cart_id == cart.id).order_by(Dish.id)
             .execution_options(populate_existing=True))
    if lock:
        query = query.with_for_update(read=True, of=Dish)
    return [(row[0], row[1]) for row in session.execute(query)]

def restaurant_ref(session: Session, cart: Cart | None) -> str | None:
    if cart is None or cart.restaurant_id is None:
        return None
    restaurant = session.get(Restaurant, cart.restaurant_id)
    return public_id(restaurant) if restaurant else None

def view_cart(session: Session, user: User, settings: Settings) -> dict[str, Any]:
    profile = profile_of(session, user)
    cart = active_cart(session, user)
    lines = lines_of(session, cart)
    return {"version": cart.version if cart else None,
            "restaurant_id": restaurant_ref(session, cart),
            "items": [{"item_id": i.id, "dish_id": public_id(d), "name": d.name, "quantity": i.quantity,
                       "unit_price_paise": d.price_paise,
                       "price_changed": d.price_paise != i.unit_price_paise,
                       "block_reason": block_reason(d, profile, settings)} for i, d in lines],
            **price([(d.price_paise, i.quantity) for i, d in lines], settings)}

def invalidate(session: Session, user_id: uuid.UUID, now: datetime) -> None:
    session.execute(update(OrderPreview).values(invalidated_at=now).where(
        OrderPreview.user_id == user_id, OrderPreview.consumed_at.is_(None),
        OrderPreview.invalidated_at.is_(None)))

def touch(session: Session, cart: Cart, now: datetime) -> None:
    cart.version += 1
    cart.updated_at = now
    invalidate(session, cart.user_id, now)

def check_orderable(restaurant: Restaurant, dish: Dish, profile: UserProfile, settings: Settings) -> None:
    if restaurant.is_open is not True:
        raise CommerceError("RESTAURANT_CLOSED")
    if restaurant.city != profile.city:
        raise CommerceError("OUTSIDE_DELIVERY_CITY")
    if not dish.is_available or not is_live(dish, settings):
        raise CommerceError("DISH_UNAVAILABLE")
    if reason := block_reason(dish, profile, settings):
        raise CommerceError(reason, dish_id=str(dish.id))

def add_item(session: Session, user: User, settings: Settings, now: datetime, dish_id: uuid.UUID,
             quantity: int, replace: bool = False, max_total_paise: int | None = None) -> None:
    profile = lock_user(session, user)
    dish = session.get(Dish, dish_id, populate_existing=True)
    if dish is None or not is_live(dish, settings):
        raise CommerceError("DISH_NOT_FOUND", 404)
    check_orderable(dish.restaurant, dish, profile, settings)
    cart = active_cart(session, user)
    if cart is None:
        cart = Cart(user_id=user.id, version=1)
        session.add(cart)
        session.flush()
    lines = lines_of(session, cart)
    if lines and cart.restaurant_id != dish.restaurant_id:
        if not replace:
            raise CommerceError("RESTAURANT_CONFLICT")
        session.execute(delete(CartItem).where(CartItem.cart_id == cart.id))
        lines = []
    cart.restaurant_id = dish.restaurant_id
    existing = next((i for i, d in lines if d.id == dish.id), None)
    total_quantity = quantity + (existing.quantity if existing else 0)
    if not 1 <= total_quantity <= MAX_QUANTITY:
        raise CommerceError("INVALID_QUANTITY", 422)
    others = [(d.price_paise, i.quantity) for i, d in lines if d.id != dish.id]
    total = price([*others, (dish.price_paise, total_quantity)], settings)["total_paise"]
    check_budget(total, budget_cap(profile, max_total_paise))
    session.flush()
    if existing:
        existing.quantity, existing.unit_price_paise = total_quantity, dish.price_paise
    else:
        session.add(CartItem(cart_id=cart.id, restaurant_id=dish.restaurant_id, dish_id=dish.id,
                             quantity=quantity, unit_price_paise=dish.price_paise))
    touch(session, cart, now)

def change_item(session: Session, user: User, settings: Settings, now: datetime, item_id: uuid.UUID,
                quantity: int | None, max_total_paise: int | None = None) -> None:
    """quantity None removes the line."""
    profile = lock_user(session, user)
    cart = active_cart(session, user)
    lines = lines_of(session, cart)
    found = next(((i, d) for i, d in lines if i.id == item_id), None)
    if cart is None or found is None:
        raise CommerceError("ITEM_NOT_FOUND", 404)
    item, dish = found
    if quantity is None:
        session.delete(item)
        if len(lines) == 1:
            session.flush()
            cart.restaurant_id = None
    else:
        if quantity > item.quantity:
            check_orderable(dish.restaurant, dish, profile, settings)
            amounts = [(d.price_paise, quantity if i.id == item_id else i.quantity) for i, d in lines]
            check_budget(price(amounts, settings)["total_paise"], budget_cap(profile, max_total_paise))
        item.quantity = quantity
    touch(session, cart, now)

def clear_cart(session: Session, user: User, now: datetime) -> None:
    lock_user(session, user)
    if cart := active_cart(session, user):
        session.execute(delete(CartItem).where(CartItem.cart_id == cart.id))
        cart.restaurant_id = None
        touch(session, cart, now)

def assess(session: Session, user: User, profile: UserProfile, settings: Settings
           ) -> tuple[Cart, Restaurant, list[tuple[CartItem, Dish]], dict[str, int], str]:
    """Full revalidation shared by preview and placement."""
    cart = active_cart(session, user)
    lines = lines_of(session, cart, lock=True)
    if cart is None or not lines:
        raise CommerceError("CART_EMPTY")
    restaurant = session.scalar(select(Restaurant).where(Restaurant.id == cart.restaurant_id)
                                .with_for_update(read=True).execution_options(populate_existing=True))
    assert restaurant is not None
    for item, dish in lines:
        check_orderable(restaurant, dish, profile, settings)
        if not 1 <= item.quantity <= MAX_QUANTITY:
            raise CommerceError("INVALID_QUANTITY", 422)
    amounts = price([(d.price_paise, i.quantity) for i, d in lines], settings)
    state = [str(cart.restaurant_id), [[str(d.id), i.quantity, d.price_paise] for i, d in lines], amounts,
             profile.diet, profile.allergens, profile.city, profile.address_line,
             profile.latitude, profile.longitude]
    return cart, restaurant, lines, amounts, digest(json.dumps(state))

def preview_order(session: Session, user: User, settings: Settings, now: datetime,
                  max_total_paise: int | None = None) -> dict[str, Any]:
    profile = lock_user(session, user)
    cart, restaurant, lines, amounts, fingerprint = assess(session, user, profile, settings)
    check_budget(amounts["total_paise"], budget_cap(profile, max_total_paise))
    if not profile.address_line:
        raise CommerceError("ADDRESS_REQUIRED")
    invalidate(session, user.id, now)
    confirmation = secrets.token_urlsafe(32)
    travel = travel_minutes(restaurant, profile, settings)
    preview = {
        "restaurant": restaurant.name, "cart_version": cart.version,
        "items": [{"name": d.name, "quantity": i.quantity, "unit_price_paise": d.price_paise}
                  for i, d in lines],
        "default_budget_paise": profile.default_budget_paise,
        "applied_budget_paise": budget_cap(profile, max_total_paise),
        "budget_overridden": max_total_paise is not None and profile.default_budget_paise is not None
        and max_total_paise > profile.default_budget_paise,
        "address": profile.address_line, "city": profile.city, **amounts,
        "eta_minutes": eta([d.prep_minutes for _, d in lines], travel),
        "requires_high_value_approval": amounts["total_paise"] > HIGH_VALUE_PAISE}
    expires = now + timedelta(seconds=settings.confirmation_ttl_seconds)
    session.add(OrderPreview(
        user_id=user.id, cart_id=cart.id, cart_version=cart.version, cart_fingerprint=fingerprint,
        token_hash=digest(confirmation), total_paise=amounts["total_paise"], created_at=now,
        expires_at=expires, snapshot={"budget_paise": max_total_paise}))
    return {**preview, "confirmation_id": confirmation, "expires_at": expires}

def place_order(session: Session, user: User, settings: Settings, now: datetime, confirmation_id: str,
                approval_id: str | None = None) -> dict[str, Any]:
    profile = lock_user(session, user)
    preview = session.scalar(select(OrderPreview).where(
        OrderPreview.token_hash == digest(confirmation_id), OrderPreview.user_id == user.id
    ).with_for_update().execution_options(populate_existing=True))
    if preview is None:
        raise CommerceError("CONFIRMATION_INVALID", 404)
    if preview.consumed_at:  # a repeat: return the order this preview already created, create nothing
        return placed_result(session, preview)
    if preview.invalidated_at:
        raise CommerceError("CONFIRMATION_STALE")
    if now >= preview.expires_at:
        raise CommerceError("CONFIRMATION_EXPIRED")
    cart, restaurant, lines, amounts, fingerprint = assess(session, user, profile, settings)
    if (cart.id, cart.version, fingerprint) != (preview.cart_id, preview.cart_version,
                                                preview.cart_fingerprint):
        raise CommerceError("CONFIRMATION_STALE")
    check_budget(amounts["total_paise"], budget_cap(profile, preview.snapshot["budget_paise"]))
    if amounts["total_paise"] > HIGH_VALUE_PAISE:
        if approval_id is None:
            approval = secrets.token_urlsafe(32)
            preview.approval_hash = digest(approval)
            return {"status": "HIGH_VALUE_APPROVAL_REQUIRED", "approval_id": approval,
                    "total_paise": amounts["total_paise"], "expires_at": preview.expires_at,
                    "requires_explicit_user_approval": True}
        if not secrets.compare_digest(digest(approval_id), preview.approval_hash or ""):
            raise CommerceError("APPROVAL_INVALID")
    travel = travel_minutes(restaurant, profile, settings)
    preps = [d.prep_minutes for _, d in lines]
    order = Order(
        user_id=user.id, restaurant_id=restaurant.id, preview_id=preview.id, **amounts,
        address_snapshot={"line": profile.address_line, "city": profile.city},
        prep_minutes=None if None in preps else max(p for p in preps if p is not None),
        travel_minutes=travel, placed_at=now, updated_at=now)
    order.items = [OrderItem(dish_id=d.id, dish_name=d.name, quantity=i.quantity, diet=d.diet,
                             allergens=d.allergens, unit_price_paise=d.price_paise,
                             line_total_paise=d.price_paise * i.quantity) for i, d in lines]
    session.add(order)
    session.flush()
    session.add(OrderStatusEvent(order_id=order.id, to_status="PLACED", source="user", occurred_at=now))
    preview.consumed_at = now
    cart.status = "CHECKED_OUT"
    return {"status": "PLACED", "order_id": order.id, "total_paise": order.total_paise,
            "eta_minutes": eta(preps, travel)}

def placed_result(session: Session, preview: OrderPreview) -> dict[str, Any]:
    order = session.scalar(select(Order).where(Order.preview_id == preview.id)
                           .execution_options(populate_existing=True))
    if order is None:
        raise CommerceError("CONFIRMATION_CONSUMED")
    return {"status": "PLACED", "order_id": order.id, "total_paise": order.total_paise,
            "eta_minutes": eta([order.prep_minutes], order.travel_minutes),
            "order_status": order.status, "replayed": True}

def order_for_confirmation(session: Session, user: User, confirmation_id: str) -> dict[str, Any] | None:
    """Verified evidence that a preview produced an order. None proves nothing about calls still running."""
    preview = session.scalar(select(OrderPreview).where(
        OrderPreview.token_hash == digest(confirmation_id), OrderPreview.user_id == user.id
    ).execution_options(populate_existing=True))
    return placed_result(session, preview) if preview is not None and preview.consumed_at else None

def own_order(session: Session, user: User, order_id: uuid.UUID, lock: bool = False) -> Order:
    query = select(Order).where(Order.id == order_id, Order.user_id == user.id)
    if lock:
        query = query.with_for_update()
    order = session.scalar(query.execution_options(populate_existing=True))
    if order is None:
        raise CommerceError("ORDER_NOT_FOUND", 404)
    return order

def events_after(session: Session, order_id: uuid.UUID, after: str | None = None) -> list[dict[str, Any]]:
    """Lifecycle order (each status occurs once). An unknown cursor replays everything."""
    rows = session.scalars(select(OrderStatusEvent).where(OrderStatusEvent.order_id == order_id))
    rank = [*FLOW, "CANCELLED"]
    events = [{"id": str(e.id), "status": e.to_status, "at": e.occurred_at.isoformat(), "source": e.source}
              for e in sorted(rows, key=lambda e: rank.index(e.to_status))]
    ids = [e["id"] for e in events]
    return events[ids.index(after) + 1:] if after in ids else events

def track_order(session: Session, user: User, order_id: uuid.UUID, after: str | None = None
                ) -> dict[str, Any]:
    order = own_order(session, user, order_id)
    return {"order_id": order.id, "status": order.status, "total_paise": order.total_paise,
            "placed_at": order.placed_at,
            "eta_minutes": eta([order.prep_minutes], order.travel_minutes),
            "events": events_after(session, order.id, after)}

def list_orders(session: Session, user: User, state: str = "all", limit: int = 20,
                offset: int = 0) -> dict[str, Any]:
    """The signed-in user's orders, newest first."""
    where = [Order.user_id == user.id]
    if state == "active":
        where.append(Order.status.in_(FLOW[:-1]))
    elif state == "past":
        where.append(Order.status.in_(("DELIVERED", "CANCELLED")))
    total = session.scalar(select(func.count()).select_from(Order).where(*where)) or 0
    rows = session.execute(select(Order, Restaurant.name).join(Restaurant, Restaurant.id == Order.restaurant_id)
                           .where(*where).order_by(Order.placed_at.desc(), Order.id).limit(limit).offset(offset))
    return {"total": total, "items": [
        {"order_id": o.id, "status": o.status, "restaurant": name, "total_paise": o.total_paise,
         "subtotal_paise": o.subtotal_paise, "delivery_fee_paise": o.delivery_fee_paise,
         "packaging_fee_paise": o.packaging_fee_paise, "tax_paise": o.tax_paise,
         "address": o.address_snapshot.get("line"), "placed_at": o.placed_at,
         "eta_minutes": eta([o.prep_minutes], o.travel_minutes), "can_cancel": o.status in CANCELLABLE,
         "items": [{"name": i.dish_name, "quantity": i.quantity, "unit_price_paise": i.unit_price_paise}
                   for i in o.items],
         "events": events_after(session, o.id)}
        for o, name in rows]}

def move(session: Session, order: Order, to: str, source: str, now: datetime) -> None:
    valid = (order.status in CANCELLABLE if to == "CANCELLED"
             else order.status in FLOW[:-1] and FLOW[FLOW.index(order.status) + 1] == to)
    if not valid:
        raise CommerceError("INVALID_TRANSITION", current=order.status)
    session.add(OrderStatusEvent(order_id=order.id, from_status=order.status, to_status=to,
                                 source=source, occurred_at=now))
    order.status, order.updated_at = to, now
    if to == "DELIVERED":
        order.delivered_at = now
    if to == "CANCELLED":
        order.cancelled_at = now

def cancel_order(session: Session, user: User, order_id: uuid.UUID, now: datetime) -> None:
    move(session, own_order(session, user, order_id, lock=True), "CANCELLED", "user", now)

def tick(session: Session, settings: Settings, now: datetime) -> int:
    """Advance each due order one step. State lives in the database, so restarts resume."""
    due = session.scalars(select(Order).where(
        Order.status.in_(FLOW[:-1]),
        Order.updated_at <= now - timedelta(seconds=settings.simulator_interval_seconds)
    ).with_for_update(skip_locked=True)).all()
    for order in due:
        move(session, order, FLOW[FLOW.index(order.status) + 1], "simulator", now)
    return len(due)

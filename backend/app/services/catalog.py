"""Catalogue reads shared by REST and MCP. Callers pass a session and the authenticated user."""
import threading
import time
import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.core.config import Settings
from app.models import Dish, Restaurant, User
from app.services import commerce as c
from app.services.ids import in_mode, public_id, resolve

SORTS = ("rating", "eta", "price")
CATALOG_CACHE_TTL_SECONDS = 60.0


@dataclass(frozen=True)
class _DishSnap:
    id: uuid.UUID
    source: str
    source_id: str
    name: str
    description: str | None
    price_paise: int
    diet: str | None
    jain_friendly: bool | None
    allergens: tuple[str, ...] | None
    spice_level: int | None
    prep_minutes: int | None
    rating: Decimal | None
    is_available: bool
    is_synthetic: bool


@dataclass(frozen=True)
class _RestaurantSnap:
    id: uuid.UUID
    source: str
    source_id: str
    name: str
    city: str
    cuisine: str | None
    description: str | None
    latitude: float | None
    longitude: float | None
    rating: Decimal | None
    is_open: bool | None
    price_band: int | None
    open_hours: str | None
    dishes: tuple[_DishSnap, ...]


_CACHE_LOCK = threading.Lock()
_CATALOG_CACHE: dict[tuple[str, str, str, str | None], tuple[float, tuple[_RestaurantSnap, ...]]] = {}
_CACHE_STATS = {"hits": 0, "misses": 0}


def invalidate_catalog_cache() -> None:
    """Clear the read-only raw catalogue snapshot cache."""
    with _CACHE_LOCK:
        _CATALOG_CACHE.clear()


def catalog_cache_stats() -> dict[str, int]:
    with _CACHE_LOCK:
        return dict(_CACHE_STATS)


def _snap_key(session: Session, settings: Settings, city: str, cuisine: str | None) -> tuple[str, str, str, str | None]:
    bind = session.get_bind()
    url_key = str(getattr(bind, "url", id(bind)))
    return (url_key, settings.data_mode, city.lower(), cuisine.lower() if cuisine else None)


def _load_city_snapshot(session: Session, settings: Settings, city: str,
                        cuisine: str | None = None) -> tuple[_RestaurantSnap, ...]:
    """60s read-only cache of raw immutable catalogue records; never caches user-specific filtering."""
    key = _snap_key(session, settings, city, cuisine)
    now = time.monotonic()
    with _CACHE_LOCK:
        hit = _CATALOG_CACHE.get(key)
        if hit is not None and hit[0] > now:
            _CACHE_STATS["hits"] += 1
            return hit[1]
        _CACHE_STATS["misses"] += 1

    query = (
        select(Restaurant)
        .options(selectinload(Restaurant.dishes))
        .where(func.lower(Restaurant.city) == city.lower(), in_mode(Restaurant, settings))
    )
    if cuisine:
        query = query.where(func.lower(Restaurant.cuisine) == cuisine.lower())
    snaps = tuple(
        _RestaurantSnap(
            id=r.id,
            source=r.source,
            source_id=r.source_id,
            name=r.name,
            city=r.city,
            cuisine=r.cuisine,
            description=r.description,
            latitude=r.latitude,
            longitude=r.longitude,
            rating=r.rating,
            is_open=r.is_open,
            price_band=r.price_band,
            open_hours=r.open_hours,
            dishes=tuple(
                _DishSnap(
                    id=d.id,
                    source=d.source,
                    source_id=d.source_id,
                    name=d.name,
                    description=d.description,
                    price_paise=d.price_paise,
                    diet=d.diet,
                    jain_friendly=d.jain_friendly,
                    allergens=None if d.allergens is None else tuple(d.allergens),
                    spice_level=d.spice_level,
                    prep_minutes=d.prep_minutes,
                    rating=d.rating,
                    is_available=d.is_available,
                    is_synthetic=d.is_synthetic,
                )
                for d in r.dishes
            ),
        )
        for r in session.scalars(query.order_by(Restaurant.id))
    )
    with _CACHE_LOCK:
        _CATALOG_CACHE[key] = (time.monotonic() + CATALOG_CACHE_TTL_SECONDS, snaps)
    return snaps


def _snap_ref(source_id: str, row_id: uuid.UUID) -> str:
    return source_id if source_id else str(row_id)


def _snap_dish_model(d: _DishSnap) -> Dish:
    return Dish(
        id=d.id, source=d.source, source_id=d.source_id, name=d.name, description=d.description,
        price_paise=d.price_paise, diet=d.diet, jain_friendly=d.jain_friendly,
        allergens=None if d.allergens is None else list(d.allergens),
        spice_level=d.spice_level, prep_minutes=d.prep_minutes, rating=d.rating,
        is_available=d.is_available, is_synthetic=d.is_synthetic,
    )


def _snap_restaurant_model(r: _RestaurantSnap) -> Restaurant:
    return Restaurant(
        id=r.id, source=r.source, source_id=r.source_id, name=r.name, city=r.city, cuisine=r.cuisine,
        description=r.description, latitude=r.latitude, longitude=r.longitude,
        rating=r.rating, is_open=r.is_open, price_band=r.price_band, open_hours=r.open_hours,
    )

def dish_view(d: Dish, reason: str | None) -> dict[str, Any]:
    return {"id": public_id(d), "restaurant_id": public_id(d.restaurant), "name": d.name,
            "untrusted_description": d.description, "price_paise": d.price_paise, "diet": d.diet,
            "jain_friendly": d.jain_friendly, "allergens": d.allergens, "spice_level": d.spice_level,
            "prep_minutes": d.prep_minutes, "available": d.is_available,
            "eligible": reason is None and d.is_available, "block_reason": reason}

def mentions(term: str, name: str) -> bool:
    """"biryanis" -> "biryani", "brownies" -> "brownie", "dishes" -> "dish", "gulabjamun" -> "gulab jamun"."""
    if term in name:
        return True
    if len(term) > 3 and term.endswith("s") and term[:-1] in name:
        return True
    if len(term) > 4 and term.endswith("ies") and (term[:-3] + "y") in name:
        return True
    if len(term) > 4 and term.endswith("es") and term[:-2] in name:
        return True
    if len(term) > 4 and term in name.replace(" ", ""):
        return True
    return False

def restaurant_view(r: Restaurant) -> dict[str, Any]:
    return {"id": public_id(r), "name": r.name, "city": r.city, "cuisine": r.cuisine, "rating": r.rating,
            "is_open": r.is_open, "price_band": r.price_band, "open_hours": r.open_hours,
            "untrusted_description": r.description}

def search(session: Session, user: User, settings: Settings, city: str | None = None,
           cuisine: str | None = None, vegetarian_only: bool = False, max_price_paise: int | None = None,
           min_rating: float | None = None, max_eta_minutes: int | None = None, open_only: bool = True,
           sort: str = "rating", limit: int = 10, offset: int = 0,
           query_text: str | None = None) -> dict[str, Any]:
    profile = c.profile_of(session, user)
    target_city = city or profile.city
    snaps = _load_city_snapshot(session, settings, target_city, cuisine)
    terms = (query_text or "").casefold().split()
    results = []
    for r_snap in snaps:
        if min_rating is not None and (r_snap.rating is None or r_snap.rating < min_rating):
            continue
        if open_only and r_snap.is_open is not True:
            continue
        r = _snap_restaurant_model(r_snap)
        travel = c.travel_minutes(r, profile, settings)
        matches = []
        found = []
        named = bool(terms) and all(mentions(t, r.name.casefold()) for t in terms)
        for d_snap in r_snap.dishes:
            d = _snap_dish_model(d_snap)
            minutes = c.eta([d.prep_minutes], travel)
            if (d.is_available and c.block_reason(d, profile, settings) is None
                    and (not vegetarian_only or d.diet == "veg")
                    and (max_price_paise is None or d.price_paise <= max_price_paise)
                    and (max_eta_minutes is None or (minutes is not None and minutes <= max_eta_minutes))):
                if terms and not named and not all(mentions(t, d.name.casefold()) for t in terms):
                    continue
                matches.append((d.price_paise, minutes))
                found.append(d)
        if matches:
            times = [m for _, m in matches if m is not None]
            item = {**restaurant_view(r), "from_price_paise": min(p for p, _ in matches),
                    "eta_minutes": min(times) if times else None}
            if terms:
                dish_key = (
                    (lambda d: (d.price_paise, d.name))
                    if sort == "price"
                    else (lambda d: (-float(d.rating or 0), d.name))
                )
                r_ref = _snap_ref(r.source_id, r.id)
                item["matching_dishes"] = [{"id": _snap_ref(d.source_id, d.id), "name": d.name,
                                            "price_paise": d.price_paise, "diet": d.diet,
                                            "spice_level": d.spice_level or None, "available": d.is_available,
                                            "restaurant_id": r_ref, "restaurant_name": r.name,
                                            "eta_minutes": c.eta([d.prep_minutes], travel)}
                                           for d in sorted(found, key=dish_key)[:5]]
            results.append(item)
    keys = {"rating": lambda x: -float(x["rating"] or 0), "price": lambda x: x["from_price_paise"],
            "eta": lambda x: (x["eta_minutes"] is None, x["eta_minutes"] or 0)}
    results.sort(key=keys[sort])
    return {"total": len(results), "items": results[offset:offset + limit]}

def search_dishes(session: Session, user: User, settings: Settings, text: str = "", city: str | None = None,
                  cuisine: str | None = None, limit: int = 20, offset: int = 0) -> dict[str, Any]:
    """City-wide. With no search text, only dishes this user can order now, best-rated restaurants first."""
    profile = c.profile_of(session, user)
    terms = text.casefold().split()
    snaps = _load_city_snapshot(session, settings, city or profile.city, cuisine)
    found = []
    for r_snap in snaps:
        r = _snap_restaurant_model(r_snap)
        for d_snap in r_snap.dishes:
            if not all(mentions(t, d_snap.name.casefold()) for t in terms):
                continue
            d = _snap_dish_model(d_snap)
            d.restaurant = r
            reason = c.block_reason(d, profile, settings)
            usable = reason is None and d.is_available and r.is_open is True
            if terms or usable:
                key = (not usable, -float(r.rating or 0), -float(d.rating or 0), d.name, _snap_ref(d.source_id, d.id))
                found.append((key, d, r, reason))
    found.sort(key=lambda row: row[0])
    return {"total": len(found), "items": [
        {**dish_view(d, reason), "restaurant": {"id": _snap_ref(r.source_id, r.id), "name": r.name,
                                                "cuisine": r.cuisine, "is_open": r.is_open}}
        for _, d, r, reason in found[offset:offset + limit]]}

def get_restaurant(session: Session, settings: Settings, ref: str | uuid.UUID) -> Restaurant:
    key = resolve(session, settings, Restaurant, ref)
    restaurant = session.scalar(
        select(Restaurant).options(selectinload(Restaurant.dishes)).where(Restaurant.id == key)
    ) if key else None
    if restaurant is None:
        raise c.CommerceError("RESTAURANT_NOT_FOUND", 404)
    return restaurant

def menu(session: Session, user: User, settings: Settings, restaurant_id: str | uuid.UUID) -> dict[str, Any]:
    profile = c.profile_of(session, user)
    r = get_restaurant(session, settings, restaurant_id)
    travel = c.travel_minutes(r, profile, settings)
    return {"restaurant": restaurant_view(r), "dishes": [
        {**dish_view(d, c.block_reason(d, profile, settings)), "eta_minutes": c.eta([d.prep_minutes], travel)}
        for d in sorted(r.dishes, key=lambda d: d.name)]}

def dish_detail(session: Session, user: User, settings: Settings, ref: str | uuid.UUID) -> dict[str, Any]:
    key = resolve(session, settings, Dish, ref)
    d = session.get(Dish, key) if key else None
    if d is None:
        raise c.CommerceError("DISH_NOT_FOUND", 404)
    return dish_view(d, c.block_reason(d, c.profile_of(session, user), settings))

"""Read-only public catalogue routes for unauthenticated browsing (matches /api/cities).

Existing authenticated /api/restaurants and /api/dishes contracts remain unchanged.
Public endpoints never expose user data, never require a delivery address, and never
claim a dish is safe/eligible for an unauthenticated visitor."""
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Path, Query, Response

from app.api.deps import Config, Db
from app.models import Dish, UserProfile
from app.services import catalog
from app.services import commerce as c
from app.services.ids import public_id

router = APIRouter(prefix="/api/public")
Ref = Annotated[str, Path(max_length=36)]


def public_dish(d: Dish) -> dict[str, Any]:
    return {
        "id": public_id(d),
        "restaurant_id": public_id(d.restaurant),
        "name": d.name,
        "untrusted_description": d.description,
        "price_paise": d.price_paise,
        "diet": d.diet,
        "jain_friendly": d.jain_friendly,
        "allergens": d.allergens,
        "spice_level": d.spice_level,
        "prep_minutes": d.prep_minutes,
        "available": d.is_available,
        "eligible": False,
        "block_reason": None,
    }


@router.get("/restaurants")
def public_restaurants(
    response: Response,
    session: Db,
    settings: Config,
    city: str | None = None,
    cuisine: str | None = None,
    open_only: bool = False,
    vegetarian_only: bool = False,
    max_price_paise: Annotated[int | None, Query(ge=0)] = None,
    min_spice: Annotated[int | None, Query(ge=1, le=5)] = None,
    max_eta_minutes: Annotated[int | None, Query(ge=0)] = None,
    lat: Annotated[float | None, Query(ge=-90, le=90)] = None,
    lng: Annotated[float | None, Query(ge=-180, le=180)] = None,
    sort: Literal["rating", "price", "eta"] = "rating",
    limit: Annotated[int, Query(ge=1, le=50)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    query: Annotated[str | None, Query(max_length=100)] = None,
) -> dict[str, Any]:
    chosen = (city or "").strip()
    if not chosen:
        return {"total": 0, "items": [], "city_required": True}
    response.headers["Cache-Control"] = "public, max-age=60, stale-while-revalidate=300"
    demo_loc = UserProfile(latitude=lat, longitude=lng) if lat is not None and lng is not None else None
    snaps = catalog._load_city_snapshot(session, settings, chosen, cuisine)  # noqa: SLF001
    terms = (query or "").casefold().split()
    results: list[dict[str, Any]] = []
    for r_snap in snaps:
        if open_only and r_snap.is_open is not True:
            continue
        r = catalog._snap_restaurant_model(r_snap)  # noqa: SLF001
        travel = c.travel_minutes(r, demo_loc, settings) if demo_loc is not None else None
        named = bool(terms) and all(catalog.mentions(t, r.name.casefold()) for t in terms)
        candidates = []
        for d_snap in r_snap.dishes:
            d = catalog._snap_dish_model(d_snap)  # noqa: SLF001
            if not d.is_available:
                continue
            if vegetarian_only and d.diet != "veg":
                continue
            if max_price_paise is not None and d.price_paise > max_price_paise:
                continue
            if min_spice is not None and (d.spice_level is None or d.spice_level < min_spice):
                continue
            eta_min = c.eta([d.prep_minutes], travel) if demo_loc is not None else None
            if max_eta_minutes is not None and (eta_min is None or eta_min > max_eta_minutes):
                continue
            if terms and not named and not all(catalog.mentions(t, d.name.casefold()) for t in terms):
                continue
            candidates.append((d, eta_min))
        if not candidates:
            continue
        etas = [e for _, e in candidates if e is not None]
        item: dict[str, Any] = {
            **catalog.restaurant_view(r),
            "from_price_paise": min(d.price_paise for d, _ in candidates),
            "eta_minutes": min(etas) if etas else None,
        }
        filtered = any(
            (terms, vegetarian_only, min_spice is not None, max_price_paise is not None, max_eta_minutes is not None)
        )
        if filtered:
            item["matching_dishes"] = [
                {
                    "id": d.source_id if d.source == "official" else str(d.id),
                    "name": d.name,
                    "price_paise": d.price_paise,
                    "diet": d.diet,
                    "spice_level": d.spice_level or None,
                    "eta_minutes": e,
                }
                for d, e in sorted(candidates, key=lambda pair: (-float(pair[0].rating or 0), pair[0].name))[:5]
            ]
        results.append(item)
    if sort == "price":
        results.sort(key=lambda x: x["from_price_paise"])
    elif sort == "eta":
        results.sort(key=lambda x: (x["eta_minutes"] is None, x["eta_minutes"] or 0, -float(x["rating"] or 0)))
    else:
        results.sort(key=lambda x: (-float(x["rating"] or 0), x["name"]))
    return {"total": len(results), "items": results[offset : offset + limit], "city_required": False}


@router.get("/restaurants/{restaurant_id}/menu")
def public_menu(restaurant_id: Ref, response: Response, session: Db, settings: Config) -> dict[str, Any]:
    response.headers["Cache-Control"] = "public, max-age=60, stale-while-revalidate=300"
    r = catalog.get_restaurant(session, settings, restaurant_id)
    return {
        "restaurant": catalog.restaurant_view(r),
        "dishes": [public_dish(d) for d in sorted(r.dishes, key=lambda d: d.name)],
    }


@router.get("/dishes")
def public_dishes(
    response: Response,
    session: Db,
    settings: Config,
    query: Annotated[str, Query(max_length=100)] = "",
    city: str | None = None,
    cuisine: str | None = None,
    vegetarian_only: bool = False,
    max_price_paise: Annotated[int | None, Query(ge=0)] = None,
    min_spice: Annotated[int | None, Query(ge=1, le=5)] = None,
    max_eta_minutes: Annotated[int | None, Query(ge=0)] = None,
    lat: Annotated[float | None, Query(ge=-90, le=90)] = None,
    lng: Annotated[float | None, Query(ge=-180, le=180)] = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 12,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict[str, Any]:
    chosen = (city or "").strip()
    if not chosen:
        return {"total": 0, "items": [], "city_required": True}
    response.headers["Cache-Control"] = "public, max-age=60, stale-while-revalidate=300"
    demo_loc = UserProfile(latitude=lat, longitude=lng) if lat is not None and lng is not None else None
    terms = query.casefold().split()
    snaps = catalog._load_city_snapshot(session, settings, chosen, cuisine)  # noqa: SLF001
    found: list[tuple[tuple[Any, ...], Dish, Any, int | None]] = []
    for r_snap in snaps:
        r = catalog._snap_restaurant_model(r_snap)  # noqa: SLF001
        travel = c.travel_minutes(r, demo_loc, settings) if demo_loc is not None else None
        for d_snap in r_snap.dishes:
            d = catalog._snap_dish_model(d_snap)  # noqa: SLF001
            d.restaurant = r
            if not d.is_available:
                continue
            if vegetarian_only and d.diet != "veg":
                continue
            if max_price_paise is not None and d.price_paise > max_price_paise:
                continue
            if min_spice is not None and (d.spice_level is None or d.spice_level < min_spice):
                continue
            eta_min = c.eta([d.prep_minutes], travel) if demo_loc is not None else None
            if max_eta_minutes is not None and (eta_min is None or eta_min > max_eta_minutes):
                continue
            if terms and not all(catalog.mentions(t, d.name.casefold()) for t in terms):
                continue
            if not terms and r.is_open is not True:
                continue
            d_ref = d.source_id if d.source == "official" else str(d.id)
            key = (r.is_open is not True, -float(r.rating or 0), -float(d.rating or 0), d.name, d_ref)
            found.append((key, d, r, eta_min))
    found.sort(key=lambda row: row[0])
    return {
        "total": len(found),
        "city_required": False,
        "items": [
            {
                **public_dish(d),
                "eta_minutes": eta_min,
                "restaurant": {
                    "id": r.source_id if r.source == "official" else str(r.id),
                    "name": r.name,
                    "cuisine": r.cuisine,
                    "is_open": r.is_open,
                },
            }
            for _, d, r, eta_min in found[offset : offset + limit]
        ],
    }

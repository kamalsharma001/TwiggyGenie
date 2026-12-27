"""Deterministic Genie Food Mood discovery layer.

Matches real catalogue dishes using verifiable attributes (dish name, cuisine,
spice_level, diet). Never invents dishes, prices, allergens, or nutritional claims.
Dataset descriptions are treated as untrusted text and never parsed as instructions."""
import re
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agent.policy import stated_budgets
from app.auth.schemas import normalize_label
from app.core.config import Settings
from app.models import Dish, Restaurant, User, UserProfile
from app.services import commerce as c
from app.services.ids import in_mode, public_id

KNOWN_CUISINES = [
    "north indian", "south indian", "chinese", "biryani", "street food",
    "healthy", "seafood", "desserts", "italian", "continental",
]

MOOD_REGISTRY: dict[str, dict[str, Any]] = {
    "comfort": {
        "id": "comfort",
        "label": "Comfort Food",
        "tagline": "Warm, homely and satisfying meals.",
        "sample_dish": "Paneer Butter Masala",
        "sample_cuisine": "North Indian",
        "cuisines": {"north indian", "south indian", "biryani", "street food"},
        "keywords": (
            "dal", "paneer butter", "khichdi", "paratha", "idli", "dosa", "upma",
            "chole", "biryani", "pav bhaji", "jeera rice", "butter chicken",
            "rogan josh", "thali", "lemon rice",
        ),
        "max_default_spice": 3,
    },
    "spicy": {
        "id": "spicy",
        "label": "Something Spicy",
        "tagline": "Bold flavours and fiery spice levels.",
        "sample_dish": "Hyderabadi Chicken Biryani",
        "sample_cuisine": "Biryani",
        "cuisines": set(),
        "keywords": (
            "schezwan", "chilli", "chettinad", "masala", "kadai", "rogan josh",
            "kung pao", "manchurian", "crab", "prawn", "fish fry", "biryani",
        ),
        "min_default_spice": 4,
    },
    "sweet": {
        "id": "sweet",
        "label": "Sweet Cravings",
        "tagline": "Desserts and classic sweet treats.",
        "sample_dish": "Gulab Jamun",
        "sample_cuisine": "Desserts",
        "cuisines": {"desserts"},
        "keywords": (
            "gulab", "jamun", "rasmalai", "brownie", "custard", "chikki",
            "sweet", "dessert", "halwa", "kheer", "cake",
        ),
    },
    "light": {
        "id": "light",
        "label": "Light & Healthy",
        "tagline": "Lighter catalogue picks based on cuisine and dish style.",
        "sample_dish": "Grilled Chicken Bowl",
        "sample_cuisine": "Healthy",
        "cuisines": {"healthy"},
        "keywords": ("salad", "quinoa", "sprouts", "khichdi", "grilled", "idli", "upma"),
        "note": "Matched by catalogue category and dish name only; nutritional values are not provided by the dataset.",
    },
}


def list_moods() -> list[dict[str, str]]:
    return [
        {
            "id": m["id"],
            "label": m["label"],
            "tagline": m["tagline"],
            "sample_dish": m["sample_dish"],
            "sample_cuisine": m["sample_cuisine"],
        }
        for m in MOOD_REGISTRY.values()
    ]


def parse_mood_followup(message: str) -> dict[str, Any]:
    """Extract optional follow-up preference constraints from plain language."""
    t = " ".join(message.lower().split())
    filters: dict[str, Any] = {}
    if not t:
        return filters

    if re.search(r"\b(less spicy|not (too )?spicy|mild|low spice|kam mirchi)\b", t):
        filters["max_spice"] = 2
    elif re.search(r"\b(extra spicy|very spicy|spicier|more spicy|zyada mirchi)\b", t):
        filters["min_spice"] = 4

    if re.search(r"\bjain\b", t):
        filters["diet"] = "jain"
    elif re.search(r"\b(only veg|veg only|vegetarian|veg options|pure veg)\b", t):
        filters["diet"] = "veg"

    if budgets := stated_budgets(message):
        filters["max_price_paise"] = min(budgets)

    for c_name in KNOWN_CUISINES:
        if c_name in t:
            filters["cuisine"] = c_name.title()
            break

    allergens: list[str] = []
    for m in re.findall(r"\b(?:no|without|avoid)\s+([a-z]+(?:\s+[a-z]+)?)", t):
        first = m.split()[0]
        if first in {"rice", "spice", "spicy", "dessert", "sweet"}:
            continue
        mapped = normalize_label(m) or normalize_label(first)
        if mapped:
            allergens.extend(mapped)
    if allergens:
        filters["allergens"] = sorted(set(allergens))

    return filters


def _match_reason(mood_id: str, dish: Dish, restaurant: Restaurant) -> str | None:
    mood = MOOD_REGISTRY[mood_id]
    name_l = dish.name.casefold()
    cuisine_l = (restaurant.cuisine or "").casefold()
    spice = dish.spice_level

    if mood_id == "comfort":
        by_kw = any(k in name_l for k in mood["keywords"])
        by_cuisine = cuisine_l in mood["cuisines"] and (spice is None or spice <= mood["max_default_spice"])
        if by_kw or by_cuisine:
            spice_txt = f", spice {spice}/5" if spice is not None else ""
            return f"Fits Comfort Food from {restaurant.cuisine or 'the menu'}{spice_txt}."
        return None

    if mood_id == "spicy":
        if spice is not None and spice >= mood["min_default_spice"]:
            return f"Bold spice level ({spice}/5) from {restaurant.cuisine or 'the menu'}."
        if spice is not None and spice >= 3 and any(k in name_l for k in mood["keywords"]):
            return f"Spiced dish ({spice}/5) matching '{dish.name}'."
        return None

    if mood_id == "sweet":
        if cuisine_l in mood["cuisines"] or any(k in name_l for k in mood["keywords"]):
            return f"Sweet treat from {restaurant.cuisine or 'the menu'}."
        return None

    if mood_id == "light":
        if cuisine_l in mood["cuisines"] or any(k in name_l for k in mood["keywords"]):
            return (
                f"Lighter style option ({restaurant.cuisine or 'catalogue dish'}). "
                "Nutritional info is not listed in the dataset."
            )
        return None

    return None


def _stricter_diet(a: str, b: str) -> str:
    rank = {"nonveg": 0, "eggetarian": 1, "veg": 2, "jain": 3}
    return a if rank.get(a, 0) >= rank.get(b, 0) else b


def find_mood_dishes(
    session: Session,
    settings: Settings,
    mood_id: str,
    *,
    user: User | None = None,
    city: str | None = None,
    message: str = "",
    cuisine: str | None = None,
    vegetarian_only: bool = False,
    max_price_paise: int | None = None,
    max_spice: int | None = None,
    limit: int = 12,
) -> dict[str, Any]:
    if mood_id not in MOOD_REGISTRY:
        raise c.CommerceError("MOOD_NOT_FOUND", 404)

    mood = MOOD_REGISTRY[mood_id]
    followup = parse_mood_followup(message)
    profile = c.profile_of(session, user) if user is not None else None
    target_city = (city or (profile.city if profile else "")).strip()

    if not target_city:
        return {
            "mood": list_moods()[[k for k in MOOD_REGISTRY].index(mood_id)],
            "moods": list_moods(),
            "city": "",
            "city_required": True,
            "applied_filters": {},
            "total": 0,
            "items": [],
            "summary": "Select a city to discover dishes matching this mood.",
            "empty_reason": "Please choose a city first.",
        }

    eff_cuisine = cuisine or followup.get("cuisine")
    eff_max_price = max_price_paise if max_price_paise is not None else followup.get("max_price_paise")
    eff_max_spice = max_spice if max_spice is not None else followup.get("max_spice")
    eff_min_spice = followup.get("min_spice")
    req_diet = "veg" if vegetarian_only else followup.get("diet")

    temp_profile: UserProfile | None = None
    if profile is not None:
        eff_diet = _stricter_diet(profile.diet, req_diet) if req_diet else profile.diet
        eff_allergens = sorted({*profile.allergens, *followup.get("allergens", [])})
        temp_profile = UserProfile(
            diet=eff_diet,
            allergens=eff_allergens,
            city=profile.city,
            default_budget_paise=profile.default_budget_paise,
        )

    stmt = select(Restaurant).where(
        func.lower(Restaurant.city) == target_city.lower(),
        in_mode(Restaurant, settings),
    )
    if eff_cuisine:
        stmt = stmt.where(func.lower(Restaurant.cuisine) == eff_cuisine.lower())

    found: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    for r in session.scalars(stmt.order_by(Restaurant.id)):
        for d in r.dishes:
            if not d.is_available:
                continue
            reason = _match_reason(mood_id, d, r)
            if reason is None:
                continue
            if eff_max_spice is not None and (d.spice_level is None or d.spice_level > eff_max_spice):
                # Allow user's "less spicy" request to override Spicy mood's default spice>=4 rule!
                continue
            if eff_min_spice is not None and (d.spice_level is None or d.spice_level < eff_min_spice):
                continue
            if eff_max_price is not None and d.price_paise > eff_max_price:
                continue
            if req_diet == "veg" and temp_profile is None and d.diet != "veg":
                continue
            if req_diet == "jain" and temp_profile is None and (d.diet != "veg" or d.jain_friendly is not True):
                continue

            block_reason: str | None = None
            eligible = False
            if temp_profile is not None:
                block_reason = c.block_reason(d, temp_profile, settings)
                eligible = block_reason is None and r.is_open is True
                # Strictly hide dishes blocked by explicit follow-up constraints.
                if block_reason is not None and r.is_open is True:
                    continue

            if not r.is_open and temp_profile is not None:
                continue

            item = {
                "id": public_id(d),
                "restaurant_id": public_id(r),
                "name": d.name,
                "price_paise": d.price_paise,
                "diet": d.diet,
                "jain_friendly": d.jain_friendly,
                "allergens": d.allergens,
                "spice_level": d.spice_level,
                "prep_minutes": d.prep_minutes,
                "available": d.is_available,
                "eligible": eligible,
                "block_reason": block_reason,
                "mood_reason": reason,
                "restaurant": {
                    "id": public_id(r),
                    "name": r.name,
                    "cuisine": r.cuisine,
                    "city": r.city,
                    "rating": str(r.rating) if r.rating is not None else None,
                    "is_open": bool(r.is_open),
                },
            }
            sort_key = (
                not bool(r.is_open),
                -float(r.rating or 0),
                -(d.spice_level or 0) if mood_id == "spicy" and eff_max_spice is None else 0,
                d.price_paise,
                d.name,
            )
            found.append((sort_key, item))

    # Deduplicate exact same dish + restaurant already impossible; sort & cap
    # If user explicitly asked "less spicy" inside "spicy" mood and default spice>=4 filtered everything out,
    # also include milder dishes from the same city matching other filters without falsely calling them "spicy".
    if not found and mood_id == "spicy" and eff_max_spice is not None:
        for r in session.scalars(stmt.order_by(Restaurant.id)):
            if not r.is_open and temp_profile is not None:
                continue
            for d in r.dishes:
                if not d.is_available or d.spice_level is None or d.spice_level > eff_max_spice:
                    continue
                if eff_max_price is not None and d.price_paise > eff_max_price:
                    continue
                if req_diet == "veg" and temp_profile is None and d.diet != "veg":
                    continue
                block_reason = c.block_reason(d, temp_profile, settings) if temp_profile is not None else None
                if temp_profile is not None and block_reason is not None:
                    continue
                found.append((
                    (not bool(r.is_open), -float(r.rating or 0), d.spice_level, d.price_paise, d.name),
                    {
                        "id": public_id(d),
                        "restaurant_id": public_id(r),
                        "name": d.name,
                        "price_paise": d.price_paise,
                        "diet": d.diet,
                        "jain_friendly": d.jain_friendly,
                        "allergens": d.allergens,
                        "spice_level": d.spice_level,
                        "prep_minutes": d.prep_minutes,
                        "available": d.is_available,
                        "eligible": block_reason is None and r.is_open is True if temp_profile is not None else False,
                        "block_reason": block_reason,
                        "mood_reason": f"Milder option ({d.spice_level}/5 spice) matching your follow-up request.",
                        "restaurant": {
                            "id": public_id(r),
                            "name": r.name,
                            "cuisine": r.cuisine,
                            "city": r.city,
                            "rating": str(r.rating) if r.rating is not None else None,
                            "is_open": bool(r.is_open),
                        },
                    },
                ))

    found.sort(key=lambda row: row[0])
    items = [row[1] for row in found[:limit]]
    applied = {
        "cuisine": eff_cuisine,
        "diet": req_diet or (temp_profile.diet if temp_profile else None),
        "allergens": temp_profile.allergens if temp_profile else [],
        "max_price_paise": eff_max_price,
        "max_spice": eff_max_spice,
        "min_spice": eff_min_spice,
    }
    if items:
        summary = (
            f"Found {len(found)} {mood['label'].lower()} "
            f"{'option' if len(found) == 1 else 'options'} in {target_city}. "
            f"Showing top {len(items)}."
        )
        if mood.get("note"):
            summary += f" {mood['note']}"
        empty_reason = None
    else:
        summary = f"No {mood['label'].lower()} dishes matched your current filters in {target_city}."
        empty_reason = (
            "Try another city, switch moods, or relax an optional filter like price or cuisine. "
            "Dietary and allergen rules were never relaxed."
        )

    return {
        "mood": list_moods()[[k for k in MOOD_REGISTRY].index(mood_id)],
        "moods": list_moods(),
        "city": target_city,
        "city_required": False,
        "applied_filters": applied,
        "total": len(found),
        "items": items,
        "summary": summary,
        "empty_reason": empty_reason,
    }
